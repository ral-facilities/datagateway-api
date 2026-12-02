from functools import wraps
import io
import logging

from icat.dumpfile import open_dumpfile
import icat.dumpfile_xml  # noqa: F401 - registers the XML backend with open_dumpfile
from icat.exception import DataConsistencyError, ICATError, ICATPrivilegesError, ICATSessionError, ICATValidationError
from icat.query import Query

from datagateway_api.common.exceptions import AuthenticationError, PythonICATError
from datagateway_api.datagateway_api.icat.helpers import requires_session_id
from datagateway_api.metadata_selector_api.helpers import INVESTIGATION_RELATED_ENTITIES
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest

log = logging.getLogger()

# The shared records the new Investigation refers to, in the order they are written. A record must be written before
# anything that refers to it, and the includes load what each one needs for its unique key
SHARED_ENTITY_INCLUDES = {
    "Facility": [],
    "Technique": [],
    "User": [],
    "Grouping": [],
    "FundingReference": [],
    "InvestigationType": ["facility"],
    "DatasetType": ["facility"],
    "SampleType": ["facility"],
    "DatafileFormat": ["facility"],
    "FacilityCycle": ["facility"],
    "Instrument": ["facility"],
    "ParameterType": ["facility", "permissibleStringValues"],
    "Study": ["user"],
    "DataCollection": [],
}
# Relationships nested inside the Investigation element: request field -> (relationship, includes)
INVESTIGATION_CHILDREN = {
    "data_collection_investigations": ("dataCollectionInvestigations", ["dataCollection"]),
    "investigation_groups": ("investigationGroups", ["grouping"]),
    "investigation_instruments": ("investigationInstruments", ["instrument"]),
    "study_investigations": ("studyInvestigations", ["study"]),
    "shifts": ("shifts", ["instrument"]),
    "funding_references": ("fundingReferences", ["funding"]),
    "investigation_users": ("investigationUsers", ["user"]),
    "keywords": ("keywords", []),
    "publications": ("publications", []),
    "investigation_facility_cycles": ("investigationFacilityCycles", ["facilityCycle"]),
    "parameters": ("parameters", ["type"]),
}
# Samples, Datasets and Datafiles are written as separate elements referring to their parent, as in python-icat's
# icatdump, so a Dataset can refer to a Sample that has already been created
SAMPLE_INCLUDES = ["investigation", "type", "parameters.type"]
DATASET_INCLUDES = [
    "investigation",
    "type",
    "sample",
    "parameters.type",
    "datasetInstruments.instrument",
    "datasetTechniques.technique",
]
DATAFILE_INCLUDES = ["dataset", "datafileFormat", "parameters.type"]
# Parameters recording each record's ID in the source ICAT: entity -> (parameter entity, type name, applicability field)
SOURCE_ID_PARAMETERS = {
    "Investigation": ("InvestigationParameter", "source_investigation_id", "applicableToInvestigation"),
    "Dataset": ("DatasetParameter", "source_dataset_id", "applicableToDataset"),
    "Datafile": ("DatafileParameter", "source_datafile_id", "applicableToDatafile"),
}
SOURCE_ID_UNITS = "N/A"
SEARCH_CHUNK_SIZE = 500
# Keeps each IN list small enough for any database ICAT runs on, as some limit how many values it can hold
ID_BATCH_SIZE = 500
ICAT_TOO_MANY_ENTITIES = "attempt to return more than"


def icat_errors_as_api_errors(function):
    """
    Decorator that turns python-icat errors into the API's errors, so they get the same responses as the rest of the
    API. Session errors are left for `requires_session_id` to handle. Internal and unknown ICAT errors can contain
    server details, so they are logged and returned with a generic message

    :param function: The function querying ICAT with python-icat
    :raises AuthenticationError: If the user is not allowed to do something
    :raises PythonICATError: For any other ICAT error, or if the data cannot be written to the ingest file
    """

    @wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ICATSessionError:
            raise
        except ICATPrivilegesError as e:
            raise AuthenticationError(str(e)) from e
        except (ICATValidationError, DataConsistencyError) as e:
            raise PythonICATError(str(e)) from e
        except ICATError as e:
            log.error("ICAT error while writing an ingest file: %s", e)
            raise PythonICATError() from e

    return wrapper


def search_in_chunks(client, query):
    """
    Runs a search one chunk at a time. ICAT refuses a search that returns more than its `maxEntities` (10000 by
    default), counting included records, so a chunk that is too big is halved and retried

    :param client: ICAT client containing an authenticated user
    :type client: :class:`icat.client.Client`
    :param query: The query, which must be ordered so the chunks are stable
    :type query: :class:`icat.query.Query`
    :return: Every matching record
    :rtype: :class:`list` of :class:`icat.entity.Entity`
    """
    records = []
    skip = 0
    chunk_size = SEARCH_CHUNK_SIZE
    while True:
        query.setLimit((skip, chunk_size))
        try:
            chunk = client.search(query)
        except ICATValidationError as e:
            if ICAT_TOO_MANY_ENTITIES not in str(e) or chunk_size == 1:
                raise
            chunk_size //= 2
            log.info("Too many entities for one %s chunk, retrying with %d records", query.entity.BeanName, chunk_size)
            continue
        records.extend(chunk)
        if len(chunk) < chunk_size:
            return records
        skip += len(chunk)


def search_records(client, entity_type, parent_field, parent_id, ids=None, includes=None):
    """
    Searches for the records of an entity that belong to a parent, as python-icat entities. ID lists are split into
    batches and results are fetched in chunks (see `search_in_chunks`), so a large investigation stays within ICAT's
    limits

    :param client: ICAT client containing an authenticated user
    :type client: :class:`icat.client.Client`
    :param entity_type: The type of entity to get
    :type entity_type: :class:`str`
    :param parent_field: The field linking the records to their parent
    :type parent_field: :class:`str`
    :param parent_id: ID of the parent, or a list of parent IDs
    :type parent_id: :class:`int` or :class:`list` of :class:`int`
    :param ids: The IDs to look for, or None to get every record of the parent
    :type ids: :class:`list` of :class:`int`
    :param includes: Paths of related entities to load with each record
    :type includes: :class:`list` of :class:`str`
    :return: The matching records
    :rtype: :class:`list` of :class:`icat.entity.Entity`
    """
    log.info("Searching %s records where %s is %s", entity_type, parent_field, parent_id)

    def in_batches(values):
        values = sorted(values)
        return [
            f"in ({', '.join(map(str, values[i : i + ID_BATCH_SIZE]))})" for i in range(0, len(values), ID_BATCH_SIZE)
        ]

    parent_conditions = in_batches(parent_id) if isinstance(parent_id, list) else [f"= {int(parent_id)}"]
    id_conditions = [None] if ids is None else in_batches(ids)

    records = []
    for parent_condition in parent_conditions:
        for id_condition in id_conditions:
            conditions = {parent_field: parent_condition}
            if id_condition is not None:
                conditions["id"] = id_condition
            query = Query(
                client,
                entity_type,
                conditions=conditions,
                includes=set(includes or []) or None,
                order=["id"],
            )
            records.extend(search_in_chunks(client, query))
    return records


def collect_shared_ids(entities, shared_ids):
    """
    Collects the IDs of the shared records that some entities refer to, including from their nested children

    :param entities: The entities to look through
    :type entities: :class:`list` of :class:`icat.entity.Entity`
    :param shared_ids: The IDs found so far for each shared entity type, updated in place
    :type shared_ids: :class:`dict` of :class:`str` to :class:`set` of :class:`int`
    """
    for entity in entities:
        for relation in entity.InstRel:
            related = getattr(entity, relation, None)
            if related is not None and related.BeanName in SHARED_ENTITY_INCLUDES:
                shared_ids[related.BeanName].add(related.id)
        for relation in entity.InstMRel:
            collect_shared_ids(getattr(entity, relation), shared_ids)


def add_source_id_parameters(client, facility, records, existing_parameter_types):
    """
    Adds a parameter to each record holding its ID in the source ICAT, so the new ICAT keeps a link back to it. The
    parameter types and parameters are only created in memory, to be written to the ingest file

    If the source records were themselves copied by the metadata selector, their parameter types already exist and are
    reused, and their old source ID parameters are replaced, so each record links to the ICAT it is copied from

    :param client: ICAT client containing an authenticated user
    :type client: :class:`icat.client.Client`
    :param facility: The facility the parameter types belong to
    :type facility: :class:`icat.entity.Entity`
    :param records: The records to add the parameters to, for each entity type in `SOURCE_ID_PARAMETERS`
    :type records: :class:`dict` of :class:`str` to :class:`list` of :class:`icat.entity.Entity`
    :param existing_parameter_types: The parameter types already being written to the ingest file
    :type existing_parameter_types: :class:`list` of :class:`icat.entity.Entity`
    :return: The new parameter types, which must be written before the records
    :rtype: :class:`list` of :class:`icat.entity.Entity`
    """
    new_parameter_types = []
    for placeholder_id, (entity_type, (parameter_entity, name, applicable_field)) in enumerate(
        SOURCE_ID_PARAMETERS.items(),
        start=1,
    ):
        parameter_type = next(
            (
                existing
                for existing in existing_parameter_types
                if existing.name == name and existing.units == SOURCE_ID_UNITS and existing.facility.id == facility.id
            ),
            None,
        )
        if parameter_type is None:
            parameter_type = client.new(
                "ParameterType",
                name=name,
                units=SOURCE_ID_UNITS,
                valueType="NUMERIC",
                description=f"ID of the {entity_type} in the source ICAT",
                facility=facility,
                **{applicable_field: True},
            )
            # python-icat caches unique keys by ID, so each in-memory parameter type needs its own placeholder ID
            parameter_type.id = -placeholder_id
            new_parameter_types.append(parameter_type)
        for record in records[entity_type]:
            record.parameters = [
                parameter for parameter in record.parameters if parameter.type.id != parameter_type.id
            ] + [client.new(parameter_entity, type=parameter_type, numericValue=record.id)]
    return new_parameter_types


@requires_session_id
@icat_errors_as_api_errors
def get_ingest_file(session_id, request: MetadataSelectorRequest, selected_ids, **kwargs):
    """
    Writes the new investigation as an ICAT ingest file in python-icat's XML dump format, which `icatingest` can load
    into another ICAT. Every record is written once with all of its fields, and refers to related records by their
    unique key instead of nesting them, so the file is self-contained and cannot recurse

    The file is one data block, written in this order: the shared records the investigation refers to (facilities,
    users, types, instruments, parameter types etc.), the investigation with its own relationships nested in it, then
    its samples, datasets and datafiles. The request must already have been checked with `check_metadata_selection`

    `name` and `visit_id` always come from the request. `title` and `summary` come from the request when supplied,
    otherwise from the source investigation. The investigation, each dataset and each datafile get a parameter holding
    their ID in the source ICAT (see `SOURCE_ID_PARAMETERS`)

    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param request: The metadata selector request
    :type request: :class:`MetadataSelectorRequest`
    :param selected_ids: The selected IDs of each related list, where None means every related record
    :type selected_ids: :class:`dict`
    :return: The ingest file
    :rtype: :class:`bytes`
    """
    client = kwargs["client"]
    investigation_id = request.id_
    selected_ids = dict(selected_ids)

    def search(field_name, includes):
        if selected_ids[field_name] == []:
            return []
        return search_records(
            client,
            INVESTIGATION_RELATED_ENTITIES[field_name],
            "investigation.id",
            investigation_id,
            selected_ids[field_name],
            includes,
        )

    datasets = search("datasets", DATASET_INCLUDES)
    # Add the samples used by the selected datasets, so no dataset refers to a sample that is not in the file
    if selected_ids["samples"] is not None:
        extra_sample_ids = {dataset.sample.id for dataset in datasets if dataset.sample} - set(selected_ids["samples"])
        selected_ids["samples"] = selected_ids["samples"] + sorted(extra_sample_ids)
    samples = search("samples", SAMPLE_INCLUDES)
    datafiles = (
        search_records(
            client,
            "Datafile",
            "dataset.id",
            [dataset.id for dataset in datasets],
            includes=DATAFILE_INCLUDES,
        )
        if datasets
        else []
    )

    investigation = client.search(
        Query(client, "Investigation", conditions={"id": f"= {investigation_id}"}, includes={"facility", "type"}),
    )[0]
    investigation.name = request.name
    investigation.visitId = request.visit_id
    if request.title is not None:
        investigation.title = request.title
    if request.summary is not None:
        investigation.summary = request.summary
    for field_name, (relationship, includes) in INVESTIGATION_CHILDREN.items():
        setattr(investigation, relationship, search(field_name, includes))

    shared_ids = {entity_type: set() for entity_type in SHARED_ENTITY_INCLUDES}
    collect_shared_ids([investigation, *samples, *datasets, *datafiles], shared_ids)
    shared = {}
    # Facilities and users are fetched last, as the other shared records refer to them
    for entity_type in [*SHARED_ENTITY_INCLUDES.keys() - {"Facility", "User"}, "User", "Facility"]:
        ids = sorted(shared_ids[entity_type])
        shared[entity_type] = (
            search_records(client, entity_type, "id", ids, includes=SHARED_ENTITY_INCLUDES[entity_type]) if ids else []
        )
        collect_shared_ids(shared[entity_type], shared_ids)

    shared["ParameterType"] += add_source_id_parameters(
        client,
        investigation.facility,
        {"Investigation": [investigation], "Dataset": datasets, "Datafile": datafiles},
        shared["ParameterType"],
    )

    ingest_file = io.BytesIO()
    with open_dumpfile(client, ingest_file, "XML", "w") as dumpfile:
        dumpfile.writedata(
            [
                *(shared[entity_type] for entity_type in SHARED_ENTITY_INCLUDES),
                [investigation],
                samples,
                datasets,
                datafiles,
            ],
        )
    return ingest_file.getvalue()
