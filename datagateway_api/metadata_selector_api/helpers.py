import logging

from object_pool import ObjectPool

from datagateway_api.common.exceptions import BadRequestError
from datagateway_api.datagateway_api.icat.filters import PythonICATWhereFilter
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest, RELATED_ENTITIES

log = logging.getLogger()


def get_related_entity_ids(python_icat, session_id, client_pool, entity_type, investigation_id, ids=None):
    """
    Gets the IDs of the records of one related entity type (e.g. Keyword) that belong to an investigation. The query
    runs as the requesting user, so only records they are allowed to see are returned

    It is used in two ways:
    - With `ids` as None, every related record of the investigation is returned. This gives the default selection
      for a list that was left out of the request
    - With a list of `ids`, only those records are queried (an `id IN (...)` condition), so at most `len(ids)` rows
      come back. Any requested ID missing from the result does not exist or does not belong to the investigation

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
    :param ids: The IDs to look for, or None to get every related record
    :type ids: :class:`list` of :class:`int`
    :return: The IDs of the matching records
    :rtype: :class:`set` of :class:`int`
    """
    log.info("Getting IDs of %s related to investigation %s", entity_type, investigation_id)

    filters = [PythonICATWhereFilter("investigation.id", investigation_id, "eq")]
    if ids is not None:
        filters.append(PythonICATWhereFilter("id", ids, "in"))

    records = python_icat.get_with_filters(
        session_id=session_id,
        entity_type=entity_type,
        filters=filters,
        client_pool=client_pool,
    )
    return {record["id"] for record in records}


def get_metadata_selection(
    python_icat: PythonICAT,
    session_id: str,
    client_pool: ObjectPool,
    request: MetadataSelectorRequest,
):
    """
    Checks a metadata selector request against ICAT and fills in any lists that were left out. It fails fast: the
    first problem found raises an error and nothing else is queried

    The checks run in this order:
    1. The investigation must exist and be visible to the user, otherwise a 404 is raised
    2. Every supplied list of the investigation's relationships is checked, even before any defaults are fetched, so
       an invalid request costs as few queries as possible. A supplied list, even an empty one, is kept as given,
       but the first list with an ID that does not belong to the investigation raises a 400
    3. Every list that was left out (None) is filled with every record of that type related to the investigation

    :param python_icat: PythonICAT instance used to query ICAT as the requesting user
    :type python_icat: :class:`PythonICAT`
    :param session_id: The session ID of the requesting user
    :type session_id: :class:`str`
    :param client_pool: Client object pool used to fetch an ICAT client
    :type client_pool: :class:`ObjectPool`
    :param request: The metadata selector request
    :type request: :class:`MetadataSelectorRequest`
    :return: The request with every list of IDs filled in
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

    requested_ids = {field_name: getattr(request, field_name) for field_name in RELATED_ENTITIES}

    selection = {}
    # Check the supplied lists first, stopping at the first ID that does not belong to the investigation
    for field_name, id_refs in requested_ids.items():
        if id_refs is None:
            continue
        ids = [id_ref.id_ for id_ref in id_refs]
        if ids:
            found_ids = get_related_entity_ids(
                python_icat,
                session_id,
                client_pool,
                RELATED_ENTITIES[field_name],
                investigation_id,
                ids,
            )
            missing_ids = sorted(set(ids) - found_ids)
            if missing_ids:
                raise BadRequestError(
                    f"Not found in investigation {investigation_id}: {field_name}: {', '.join(map(str, missing_ids))}",
                )
        selection[field_name] = ids

    # Only once the request is valid, fill each list that was left out with every related record
    for field_name, id_refs in requested_ids.items():
        if id_refs is None:
            related_ids = get_related_entity_ids(
                python_icat,
                session_id,
                client_pool,
                RELATED_ENTITIES[field_name],
                investigation_id,
            )
            selection[field_name] = sorted(related_ids)

    # Return the request in the same shape, with every list filled in
    return {
        **request.model_dump(by_alias=True, include={"id_", "name", "visit_id", "title", "summary"}),
        **{field_name: [{"id": id_} for id_ in selection[field_name]] for field_name in RELATED_ENTITIES},
    }
