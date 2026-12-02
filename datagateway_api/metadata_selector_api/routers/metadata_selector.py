from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.security import HTTPAuthorizationCredentials
from object_pool import ObjectPool

from datagateway_api.auth.session_bearer import SessionBearer
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.helpers import check_metadata_selection
from datagateway_api.metadata_selector_api.ingest_file import get_ingest_file
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest

SessionId = Annotated[HTTPAuthorizationCredentials, Depends(SessionBearer())]


def metadata_selector_endpoints(python_icat: PythonICAT, client_pool: ObjectPool) -> APIRouter:
    router = APIRouter(tags=["Metadata Selector"])

    @router.post(
        "/investigations",
        summary="Post a new Investigation as an ICAT ingest file",
        description=(
            "Create an ICAT ingest file for a new Investigation copied from an existing one.\n\n"
            "`id` is the source Investigation. `name`, `visit_id`, `title` and `summary` describe the new one, and "
            "`title` and `summary` default to the source's.\n\n"
            "Each list (e.g. `datasets`, `keywords`) gives the IDs of the source records to copy. Leave a list out to "
            "copy every record of that type, or send `[]` to copy none.\n\n"
            "Returns XML in python-icat's dump format, ready for `icatingest`. The Investigation, Datasets and "
            "Datafiles each get a `source_*_id` parameter with their ID in the source ICAT."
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
    def post_investigation(
        session_id: SessionId,
        request: MetadataSelectorRequest,
    ) -> Response:
        selected_ids = check_metadata_selection(python_icat, session_id, client_pool, request)
        ingest_file = get_ingest_file(
            session_id=session_id,
            request=request,
            selected_ids=selected_ids,
            client_pool=client_pool,
        )
        return Response(content=ingest_file, media_type="application/xml")

    return router
