import logging

from object_pool import ObjectPool

from datagateway_api.common.exceptions import BadRequestError, PythonICATError
from datagateway_api.datagateway_api.icat.filters import (
    PythonICATIncludeFilter,
    PythonICATLimitFilter,
    PythonICATOrderFilter,
    PythonICATSkipFilter,
    PythonICATWhereFilter,
)
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest, RELATED_ENTITIES

log = logging.getLogger()

# For each request field: the Investigation relationship it maps to, and the paths to include so every record has what
# a new ICAT needs to recreate it. Following the ICAT schema, cascaded (owned) relationships are followed downwards and
# shared references bring the references in their uniqueness constraint. Back-references to the parent and the
# collections of shared records are never included, which stops the nesting from recursing
RELATIONSHIPS = {
    "data_collection_investigations": ("dataCollectionInvestigations", ["dataCollection"]),
    "samples": ("samples", ["type.facility", "parameters.type.facility", "parameters.type.permissibleStringValues"]),
    "investigation_groups": ("investigationGroups", ["grouping"]),
    "investigation_instruments": ("investigationInstruments", ["instrument.facility"]),
    "study_investigations": ("studyInvestigations", ["study.user"]),
    "shifts": ("shifts", ["instrument.facility"]),
    "funding_references": ("fundingReferences", ["funding"]),
    "investigation_users": ("investigationUsers", ["user"]),
    "keywords": ("keywords", []),
    "datasets": (
        "datasets",
        [
            "type.facility",
            "sample",
            "parameters.type.facility",
            "parameters.type.permissibleStringValues",
            "datasetInstruments.instrument.facility",
            "datasetTechniques.technique",
        ],
    ),
    "publications": ("publications", []),
    "investigation_facility_cycles": ("investigationFacilityCycles", ["facilityCycle.facility"]),
    "parameters": ("parameters", ["type.facility", "type.permissibleStringValues"]),
}
INVESTIGATION_INCLUDES = ["facility", "type.facility"]
# `dataset` is only included so each datafile can be put under its dataset, and is then removed
DATAFILE_INCLUDES = [
    "dataset",
    "datafileFormat.facility",
    "parameters.type.facility",
    "parameters.type.permissibleStringValues",
]
# ICAT's default maxIdsInQuery, which also keeps IN lists under Oracle's limit of 1000
ID_BATCH_SIZE = 500
PAGE_SIZE = 500
ICAT_TOO_MANY_ENTITIES = "attempt to return more than"


def _batches(ids, size=ID_BATCH_SIZE):
    return [ids[start : start + size] for start in range(0, len(ids), size)]


def _get_all_pages(python_icat, session_id, client_pool, entity_type, filters):
    """
    Gets every record matching the filters, one page at a time. ICAT refuses a search that returns more than its
    `maxEntities` (10000 by default), counting included records, so a page that is too big is halved and retried

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param entity_type: The type of entity to get
    :type entity_type: :class:`str`
    :param filters: The filters for the query, which must include an order so the pages are stable
    :type filters: :class:`list` of :class:`QueryFilter`
    :return: Every matching record, as dictionaries
    :rtype: :class:`list` of :class:`dict`
    """
    records = []
    skip = 0
    page_size = PAGE_SIZE
    while True:
        try:
            page = python_icat.get_with_filters(
                session_id=session_id,
                entity_type=entity_type,
                filters=[*filters, PythonICATSkipFilter(skip), PythonICATLimitFilter(page_size)],
                client_pool=client_pool,
            )
        except PythonICATError as e:
            if ICAT_TOO_MANY_ENTITIES not in str(e) or page_size == 1:
                raise
            page_size //= 2
            log.info("Too many entities for one %s page, retrying with %d records", entity_type, page_size)
            continue
        records.extend(page)
        if len(page) < page_size:
            return records
        skip += len(page)


def get_related_records(
    python_icat,
    session_id,
    client_pool,
    entity_type,
    parent_id,
    ids=None,
    includes=None,
    parent_field="investigation.id",
):
    """
    Gets the records of an entity that belong to a parent, by default an investigation. The query runs as the
    requesting user, so only records they are allowed to see are returned

    Long lists of IDs are split into batches and the results are fetched a page at a time, so a large investigation
    stays within ICAT's limits.

    It is used in two ways:
    - With `ids` as None, every record of the parent is returned. This gives the default selection for a list that was
      left out of the request
    - With a list of `ids`, only those records are queried (an `id IN (...)` condition), so at most `len(ids)` rows
      come back. Any requested ID missing from the result does not exist or does not belong to the parent

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param entity_type: The type of entity to get
    :type entity_type: :class:`str`
    :param parent_id: ID of the parent, or a list of parent IDs
    :type parent_id: :class:`int` or :class:`list` of :class:`int`
    :param ids: The IDs to look for, or None to get every record of the parent
    :type ids: :class:`list` of :class:`int`
    :param includes: Paths of related entities to nest in each record
    :type includes: :class:`list` of :class:`str`
    :param parent_field: The field linking the records to their parent
    :type parent_field: :class:`str`
    :return: The matching records, as dictionaries ordered by ID
    :rtype: :class:`list` of :class:`dict`
    """
    log.info("Getting %s records where %s is %s", entity_type, parent_field, parent_id)

    parent_filters = (
        [PythonICATWhereFilter(parent_field, batch, "in") for batch in _batches(sorted(parent_id))]
        if isinstance(parent_id, list)
        else [PythonICATWhereFilter(parent_field, parent_id, "eq")]
    )
    id_filters = (
        [None] if ids is None else [PythonICATWhereFilter("id", batch, "in") for batch in _batches(sorted(ids))]
    )

    records = []
    for parent_filter in parent_filters:
        for id_filter in id_filters:
            filters = [parent_filter, PythonICATOrderFilter("id", "asc")]
            if id_filter is not None:
                filters.append(id_filter)
            if includes:
                filters.append(PythonICATIncludeFilter(includes))
            records.extend(_get_all_pages(python_icat, session_id, client_pool, entity_type, filters))
    return sorted(records, key=lambda record: record["id"])


def _remove_unloaded_relations(value):
    """
    Removes relations that were never loaded but still appear in the records. `entity_to_dict` outputs a relation
    wherever its name is in the include paths, so a dataset's `sample` gains an empty `type` and `parameters`, and a
    permissible string value gains a `type` that points back to its own parameter type

    :param value: A record, list of records, or field value to clean in place
    :type value: :class:`dict` or :class:`list` or any field value
    """
    if isinstance(value, list):
        for item in value:
            _remove_unloaded_relations(item)
    elif isinstance(value, dict):
        if isinstance(value.get("sample"), dict):
            value["sample"].pop("type", None)
            value["sample"].pop("parameters", None)
        for permissible_value in value.get("permissibleStringValues") or []:
            permissible_value.pop("type", None)
        for field_value in value.values():
            _remove_unloaded_relations(field_value)


def check_metadata_selection(
    python_icat: PythonICAT,
    session_id: str,
    client_pool: ObjectPool,
    request: MetadataSelectorRequest,
):
    """
    Checks a metadata selector request against ICAT, failing fast: the first problem found raises an error and nothing
    else is queried. Only IDs are queried, so an invalid request never triggers the expensive fetching

    1. The source investigation must exist and be visible to the user, otherwise a 404 is raised
    2. Every supplied list is checked in turn. A supplied list, even an empty one, is kept as given, but the first list
       with an ID that does not belong to the investigation raises a 400

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param request: The metadata selector request
    :type request: :class:`MetadataSelectorRequest`
    :return: The source investigation (with its facility and type), and the selected IDs of each related list, where
        None means every related record
    :rtype: :class:`tuple` of :class:`dict` and :class:`dict`
    :raises MissingRecordError: If the investigation cannot be found
    :raises BadRequestError: If a supplied ID does not belong to the investigation
    """
    investigation_id = request.id_
    # Raises a MissingRecordError (404) if the investigation does not exist or the user cannot see it
    investigation = python_icat.get_with_id(
        session_id=session_id,
        entity_type="Investigation",
        id_=investigation_id,
        includes=INVESTIGATION_INCLUDES,
        client_pool=client_pool,
    )

    selected_ids = {}
    for field_name in RELATED_ENTITIES:
        id_refs = getattr(request, field_name)
        if id_refs is None:
            selected_ids[field_name] = None
            continue
        ids = [id_ref.id_ for id_ref in id_refs]
        if ids:
            found = get_related_records(
                python_icat,
                session_id,
                client_pool,
                RELATED_ENTITIES[field_name],
                investigation_id,
                ids,
            )
            missing_ids = sorted(set(ids) - {record["id"] for record in found})
            if missing_ids:
                raise BadRequestError(
                    f"Not found in investigation {investigation_id}: {field_name}: {', '.join(map(str, missing_ids))}",
                )
        selected_ids[field_name] = ids
    return investigation, selected_ids


def get_metadata_selection(
    python_icat: PythonICAT,
    session_id: str,
    client_pool: ObjectPool,
    request: MetadataSelectorRequest,
):
    """
    Builds the full document of a new investigation from the selected records of an existing (source) investigation,
    with every field and the related records a new ICAT needs to ingest it. It fails fast: the first problem found
    raises an error and nothing else is queried

    The steps run in this order:
    1. The source investigation must exist and be visible to the user, otherwise a 404 is raised
    2. Every supplied list is checked before anything else is fetched. A supplied list, even an empty one, is kept as
       given, but the first list with an ID that does not belong to the investigation raises a 400
    3. The selected datasets are fetched, and the samples they use are added to the selected samples, so the new ICAT
       never gets a dataset pointing at a missing sample
    4. Every other relationship is fetched in full. A list that was left out selects every related record
    5. The datafiles of the selected datasets are fetched and nested under their datasets

    `name` and `visit_id` always come from the request. `title` and `summary` come from the request when supplied,
    otherwise from the source investigation. Every other field comes from the source investigation

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param request: The metadata selector request
    :type request: :class:`MetadataSelectorRequest`
    :return: The new investigation, with every selected related record nested in it
    :rtype: :class:`dict`
    :raises MissingRecordError: If the investigation cannot be found
    :raises BadRequestError: If a supplied ID does not belong to the investigation
    """
    investigation_id = request.id_
    investigation, selected_ids = check_metadata_selection(python_icat, session_id, client_pool, request)

    def fetch(field_name):
        if selected_ids[field_name] == []:
            return []
        return get_related_records(
            python_icat,
            session_id,
            client_pool,
            RELATED_ENTITIES[field_name],
            investigation_id,
            selected_ids[field_name],
            includes=RELATIONSHIPS[field_name][1],
        )

    records = {"datasets": fetch("datasets")}

    # Add the samples used by the selected datasets, so no dataset points at a sample that is not sent
    if selected_ids["samples"] is not None:
        dataset_sample_ids = {dataset["sample"]["id"] for dataset in records["datasets"] if dataset.get("sample")}
        extra_sample_ids = sorted(dataset_sample_ids - set(selected_ids["samples"]))
        if extra_sample_ids:
            log.info("Adding samples %s used by the selected datasets", extra_sample_ids)
            selected_ids["samples"] = selected_ids["samples"] + extra_sample_ids

    for field_name in RELATED_ENTITIES:
        if field_name not in records:
            records[field_name] = fetch(field_name)

    # Nest the datafiles of the selected datasets under their datasets
    datasets_by_id = {dataset["id"]: {**dataset, "datafiles": []} for dataset in records["datasets"]}
    if datasets_by_id:
        datafiles = get_related_records(
            python_icat,
            session_id,
            client_pool,
            "Datafile",
            list(datasets_by_id),
            includes=DATAFILE_INCLUDES,
            parent_field="dataset.id",
        )
        for datafile in datafiles:
            datasets_by_id[datafile.pop("dataset")["id"]]["datafiles"].append(datafile)
    records["datasets"] = list(datasets_by_id.values())
    _remove_unloaded_relations(records)

    investigation["name"] = request.name
    investigation["visitId"] = request.visit_id
    if request.title is not None:
        investigation["title"] = request.title
    if request.summary is not None:
        investigation["summary"] = request.summary
    for field_name, (relationship, _) in RELATIONSHIPS.items():
        investigation[relationship] = records[field_name]
    return investigation
