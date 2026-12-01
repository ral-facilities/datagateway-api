import io
import logging

from icat.dumpfile import open_dumpfile
import icat.dumpfile_xml  # noqa: F401 - registers the XML backend with open_dumpfile
from icat.query import Query

from datagateway_api.datagateway_api.icat.helpers import requires_session_id
from datagateway_api.metadata_selector_api.helpers import ID_BATCH_SIZE
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest, RELATED_ENTITIES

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
SEARCH_CHUNK_SIZE = 100


def search_records(client, entity_type, parent_field, parent_id, ids=None, includes=None):
    """
    Searches for the records of an entity that belong to a parent, as python-icat entities. ID lists are split into
    batches and results are fetched in chunks, so a large investigation stays within ICAT's limits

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
            records.extend(client.searchChunked(query, chunksize=SEARCH_CHUNK_SIZE))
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


@requires_session_id
def get_ingest_file(session_id, request: MetadataSelectorRequest, selected_ids, **kwargs):
    """
    Writes the new investigation as an ICAT ingest file in python-icat's XML dump format, which `icatingest` can load
    into another ICAT. Every record is written once with all of its fields, and refers to related records by their
    unique key instead of nesting them, so the file is self-contained and cannot recurse

    The file is one data block, written in this order: the shared records the investigation refers to (facilities,
    users, types, instruments, parameter types etc.), the investigation with its own relationships nested in it, then
    its samples, datasets and datafiles. The request must already have been checked with `check_metadata_selection`

    `name` and `visit_id` always come from the request. `title` and `summary` come from the request when supplied,
    otherwise from the source investigation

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
            RELATED_ENTITIES[field_name],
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
