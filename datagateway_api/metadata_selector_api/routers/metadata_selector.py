from typing import Annotated, Type

from fastapi import APIRouter, Depends, Response
from fastapi.security import HTTPAuthorizationCredentials
from object_pool import ObjectPool
from pydantic import BaseModel

from datagateway_api.auth.session_bearer import SessionBearer
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.helpers import check_metadata_selection, get_metadata_selection
from datagateway_api.metadata_selector_api.ingest_file import get_ingest_file
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest

SessionId = Annotated[HTTPAuthorizationCredentials, Depends(SessionBearer())]


def metadata_selector_endpoints(
    python_icat: PythonICAT,
    client_pool: ObjectPool,
    dg_models: dict[str, Type[BaseModel]],
) -> APIRouter:
    router = APIRouter(tags=["Metadata Selector"])

    @router.post(
        "/investigations",
        summary="Post a new Investigation",
        description=(
            "Post a new Investigation made from the data and metadata of an existing one. `id` is the ID of the "
            "existing (source) Investigation, and `name`, `visit_id`, `title` and `summary` describe the new one. "
            "`title` and `summary` default to the source Investigation's.\n\n"
            "Each list (`samples`, `keywords`, `datasets`, `investigation_users` etc.) holds the IDs of the source "
            "Investigation's related records to copy. A list that is not supplied copies every related record of that "
            "type, while a supplied list, even an empty one, is used as given. Every supplied ID must belong to the "
            "source Investigation. Samples used by the selected Datasets are always added.\n\n"
            "Returns the full new Investigation, ready to be ingested into another ICAT: every field, with each "
            "selected related record nested in it along with the records it refers to (e.g. users, parameter types, "
            "instruments), and the Datafiles of each Dataset."
        ),
        response_model=dg_models["Investigation"],
        response_model_exclude_unset=True,
        responses={
            200: {"description": "Success - returns the full new Investigation"},
            400: {"description": "Bad request - Some IDs do not belong to the source Investigation"},
            401: {"description": "Unauthorized - No session ID found in HTTP Auth. header"},
            403: {"description": "Forbidden - The session ID provided is invalid"},
            404: {"description": "No such record - Unable to find the source Investigation in ICAT"},
        },
    )
    def post_investigation(
        session_id: SessionId,
        request: MetadataSelectorRequest,
    ):
        return get_metadata_selection(
            python_icat=python_icat,
            session_id=session_id,
            client_pool=client_pool,
            request=request,
        )

    @router.post(
        "/investigations/xml",
        summary="Post a new Investigation as an ICAT ingest file",
        description=(
            "Takes the same request as `POST /investigations` and applies the same checks and selection rules, but "
            "returns the new Investigation as an ICAT ingest file in python-icat's XML dump format, which `icatingest` "
            "can load straight into another ICAT.\n\n"
            "Every record is written once, with all of its fields, and refers to related records by their unique key "
            "rather than nesting them. The file is self-contained: it starts with the shared records the "
            "Investigation refers to (facilities, users, types, instruments, parameter types etc.), followed by the "
            "Investigation, its Samples, Datasets and Datafiles. IDs and audit fields are not included, as the new "
            "ICAT assigns its own."
        ),
        response_class=Response,
        responses={
            200: {
                "description": "Success - returns the new Investigation as an ICAT ingest file",
                "content": {"application/xml": {}},
            },
            400: {"description": "Bad request - Some IDs do not belong to the source Investigation"},
            401: {"description": "Unauthorized - No session ID found in HTTP Auth. header"},
            403: {"description": "Forbidden - The session ID provided is invalid"},
            404: {"description": "No such record - Unable to find the source Investigation in ICAT"},
        },
    )
    def post_investigation_xml(
        session_id: SessionId,
        request: MetadataSelectorRequest,
    ) -> Response:
        _, selected_ids = check_metadata_selection(python_icat, session_id, client_pool, request)
        ingest_file = get_ingest_file(
            session_id=session_id,
            request=request,
            selected_ids=selected_ids,
            client_pool=client_pool,
        )
        return Response(content=ingest_file, media_type="application/xml")

    return router
