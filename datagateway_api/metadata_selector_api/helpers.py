import logging

from object_pool import ObjectPool

from datagateway_api.common.exceptions import BadRequestError
from datagateway_api.datagateway_api.icat.filters import PythonICATWhereFilter
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest

log = logging.getLogger()

# The ICAT entity of each related list in the request
INVESTIGATION_RELATED_ENTITIES = {
    "data_collection_investigations": "DataCollectionInvestigation",
    "samples": "Sample",
    "investigation_groups": "InvestigationGroup",
    "investigation_instruments": "InvestigationInstrument",
    "study_investigations": "StudyInvestigation",
    "shifts": "Shift",
    "funding_references": "InvestigationFunding",
    "investigation_users": "InvestigationUser",
    "keywords": "Keyword",
    "datasets": "Dataset",
    "publications": "Publication",
    "investigation_facility_cycles": "InvestigationFacilityCycle",
    "parameters": "InvestigationParameter",
}
# ICAT's default maxIdsInQuery, which also keeps IN lists under Oracle's limit of 1000
ID_BATCH_SIZE = 500


def _batches(ids):
    return [ids[start : start + ID_BATCH_SIZE] for start in range(0, len(ids), ID_BATCH_SIZE)]


def get_related_record_ids(python_icat, session_id, client_pool, entity_type, investigation_id, ids):
    """
    Gets which of the given IDs are records of an entity that belong to an investigation. The query runs as the
    requesting user, so only records they are allowed to see are returned. The IDs are queried in batches, so a long
    list stays within ICAT's limits

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param entity_type: The type of entity related to the investigation
    :type entity_type: :class:`str`
    :param investigation_id: ID of the investigation
    :type investigation_id: :class:`int`
    :param ids: The IDs to look for
    :type ids: :class:`list` of :class:`int`
    :return: The IDs that were found
    :rtype: :class:`set` of :class:`int`
    """
    log.info("Checking %d %s IDs belong to investigation %s", len(ids), entity_type, investigation_id)

    found_ids = set()
    for id_batch in _batches(sorted(ids)):
        records = python_icat.get_with_filters(
            session_id=session_id,
            entity_type=entity_type,
            filters=[
                PythonICATWhereFilter("investigation.id", investigation_id, "eq"),
                PythonICATWhereFilter("id", id_batch, "in"),
            ],
            client_pool=client_pool,
        )
        found_ids |= {record["id"] for record in records}
    return found_ids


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
    :return: The selected IDs of each related list, where None means every related record
    :rtype: :class:`dict`
    :raises MissingRecordError: If the investigation cannot be found
    :raises BadRequestError: If a supplied ID does not belong to the investigation
    """
    investigation_id = request.id_
    # Raises a MissingRecordError (404) if the investigation does not exist or the user cannot see it
    python_icat.get_with_id(
        session_id=session_id,
        entity_type="Investigation",
        id_=investigation_id,
        client_pool=client_pool,
    )

    selected_ids = {}
    for field_name in INVESTIGATION_RELATED_ENTITIES:
        id_refs = getattr(request, field_name)
        if id_refs is None:
            selected_ids[field_name] = None
            continue
        ids = [id_ref.id_ for id_ref in id_refs]
        if ids:
            found_ids = get_related_record_ids(
                python_icat,
                session_id,
                client_pool,
                INVESTIGATION_RELATED_ENTITIES[field_name],
                investigation_id,
                ids,
            )
            missing_ids = sorted(set(ids) - found_ids)
            if missing_ids:
                raise BadRequestError(
                    f"Not found in investigation {investigation_id}: {field_name}: {', '.join(map(str, missing_ids))}",
                )
        selected_ids[field_name] = ids

    return selected_ids
