from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials
from object_pool import ObjectPool

from datagateway_api.auth.session_bearer import SessionBearer
from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
from datagateway_api.metadata_selector_api.helpers import get_metadata_selection
from datagateway_api.metadata_selector_api.models import MetadataSelectorRequest, MetadataSelectorResponse

SessionId = Annotated[HTTPAuthorizationCredentials, Depends(SessionBearer())]


def metadata_selector_endpoints(python_icat: PythonICAT, client_pool: ObjectPool) -> APIRouter:
    router = APIRouter(tags=["Metadata Selector"])

    @router.post(
        "/investigations",
        summary="Post a new Investigation",
        description=(
            "Post a new Investigation made from the data and metadata of an existing one. `id` is the ID of the "
            "existing (source) Investigation, and `name`, `visit_id`, `title` and `summary` describe the new one.\n\n"
            "Each list (`samples`, `keywords`, `datasets`, `investigation_users` etc.) holds the IDs of the source "
            "Investigation's related records to copy. A list that is not supplied copies every related record of that "
            "type, while a supplied list, even an empty one, is used as given. Every supplied ID must belong to the "
            "source Investigation.\n\n"
            "Returns the new Investigation with every list filled in."
        ),
        response_model=MetadataSelectorResponse,
        responses={
            200: {"description": "Success - returns the new Investigation with every list of IDs filled in"},
            400: {"description": "Bad request - Some IDs do not belong to the source Investigation"},
            401: {"description": "Unauthorized - No session ID found in HTTP Auth. header"},
            403: {"description": "Forbidden - The session ID provided is invalid"},
            404: {"description": "No such record - Unable to find the source Investigation in ICAT"},
        },
    )
    def post_investigation(
        session_id: SessionId,
        request: MetadataSelectorRequest,
    ) -> MetadataSelectorResponse:
        return get_metadata_selection(
            python_icat=python_icat,
            session_id=session_id,
            client_pool=client_pool,
            request=request,
        )

    return router
