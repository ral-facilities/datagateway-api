import logging

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from datagateway_api.common.config import config
from datagateway_api.common.exceptions import ApiError
from datagateway_api.common.logger_setup import LOGGING_CONFIG_FILE_PATH, setup_logger
from datagateway_api.read_only_api.routers.entities import (
    data_publication_endpoints,
    datafile_endpoints,
    dataset_endpoints,
    facility_cycle_endpoints,
    instrument_endpoints,
    investigation_endpoints,
    investigation_user_endpoints,
)
from datagateway_api.search_api.models import Dataset, Instrument, ScoredDocument, Document

# Check which APIs are enabled
datagateway_api_enabled = config.datagateway_api is not None
read_only_api_enabled = config.read_only_api is not None
search_api_enabled = config.search_api is not None
metadata_selector_api_enabled = config.metadata_selector_api is not None

if datagateway_api_enabled or read_only_api_enabled or metadata_selector_api_enabled:
    from datagateway_api.auth.session_bearer import SessionBearer
    from datagateway_api.common.entity_endpoint_dict import endpoints
    from datagateway_api.datagateway_api.build_models import build_datagateway_api_model
    from datagateway_api.datagateway_api.icat.icat_client_pool import create_client_pool
    from datagateway_api.datagateway_api.icat.python_icat import PythonICAT
    from datagateway_api.datagateway_api.routers.entity import create_collection_router
    from datagateway_api.datagateway_api.routers.ping import ping_endpoint
    from datagateway_api.datagateway_api.routers.sessions import sessions_endpoints

if search_api_enabled:
    from datagateway_api.search_api.routers.entity import create_search_collection_router

if metadata_selector_api_enabled:
    from datagateway_api.metadata_selector_api.routers.metadata_selector import metadata_selector_endpoints

setup_logger()
logger = logging.getLogger()
enabled_apis = []
if datagateway_api_enabled:
    enabled_apis.append("datagateway-api")
if read_only_api_enabled:
    enabled_apis.append("read-only-api")
if search_api_enabled:
    enabled_apis.append("search-api")
if metadata_selector_api_enabled:
    enabled_apis.append("metadata-selector-api")
logger.info("Logging now setup: %s", ", ".join(enabled_apis))


async def custom_api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    logger.exception(exc)
    return JSONResponse(
        status_code=getattr(exc, "status_code", ApiError.status_code),
        content={"message": str(exc)},
    )


# catch-all for unexpected exceptions
async def custom_general_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    """
    Handles all uncaught exceptions to prevent internal server errors from leaking.
    """
    logger.exception(exc)
    return JSONResponse(
        status_code=500,
        content={"message": "Something went wrong"},
    )


def register_common_handlers(fastapi_app: FastAPI) -> None:
    fastapi_app.add_exception_handler(ApiError, custom_api_error_handler)
    fastapi_app.add_exception_handler(Exception, custom_general_exception_handler)


def enable_cors(fastapi_app: FastAPI) -> None:
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=config.api.allowed_cors_origins,
        allow_credentials=True,
        allow_methods=config.api.allowed_cors_methods,
        allow_headers=config.api.allowed_cors_headers,
    )


def create_datagateway_app() -> FastAPI:
    datagateway_app = FastAPI(title="DataGateway API", separate_input_output_schemas=False)
    enable_cors(datagateway_app)
    register_common_handlers(datagateway_app)
    python_icat = PythonICAT()
    icat_client_pool = create_client_pool()
    dg_models = build_datagateway_api_model(client_pool=icat_client_pool)
    for endpoint_name, entity_name in endpoints.items():
        router = create_collection_router(
            endpoint_name,
            entity_name,
            dg_models,
            python_icat,
            client_pool=icat_client_pool,
        )
        datagateway_app.include_router(router, dependencies=[Depends(SessionBearer())])

    datagateway_app.include_router(ping_endpoint(python_icat, client_pool=icat_client_pool))
    datagateway_app.include_router(sessions_endpoints(python_icat, client_pool=icat_client_pool))

    return datagateway_app


def create_read_only_app() -> FastAPI:
    read_only_app = FastAPI(title="Read Only API")
    enable_cors(read_only_app)
    register_common_handlers(read_only_app)
    python_icat = PythonICAT()
    icat_client_pool = create_client_pool()
    read_only_app.include_router(instrument_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(facility_cycle_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(data_publication_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(investigation_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(dataset_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(datafile_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(investigation_user_endpoints(python_icat=python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(ping_endpoint(python_icat, client_pool=icat_client_pool))
    read_only_app.include_router(sessions_endpoints(python_icat, client_pool=icat_client_pool))

    return read_only_app


def create_search_api_app() -> FastAPI:
    search_api_app = FastAPI(title="Search API", separate_input_output_schemas=False)
    enable_cors(search_api_app)
    register_common_handlers(search_api_app)
    search_api_app.include_router(
        router=create_search_collection_router(
            entity_name="Dataset",
            endpoint_name="Datasets",
            model=Dataset,
            add_file_endpoints=True,
        ),
    )
    search_api_app.include_router(
        router=create_search_collection_router(
            entity_name="Document",
            endpoint_name="Documents",
            model=ScoredDocument | Document,
            add_file_endpoints=False,
        ),
    )
    search_api_app.include_router(
        router=create_search_collection_router(
            entity_name="Instrument",
            endpoint_name="Instruments",
            model=Instrument,
            add_file_endpoints=False,
        ),
    )

    return search_api_app


def create_metadata_selector_app() -> FastAPI:
    metadata_selector_app = FastAPI(title="Metadata Selector API", separate_input_output_schemas=False)
    enable_cors(metadata_selector_app)
    register_common_handlers(metadata_selector_app)
    python_icat = PythonICAT()
    icat_client_pool = create_client_pool()
    dg_models = build_datagateway_api_model(client_pool=icat_client_pool)
    metadata_selector_app.include_router(
        metadata_selector_endpoints(python_icat=python_icat, client_pool=icat_client_pool, dg_models=dg_models),
    )
    metadata_selector_app.include_router(ping_endpoint(python_icat, client_pool=icat_client_pool))
    metadata_selector_app.include_router(sessions_endpoints(python_icat, client_pool=icat_client_pool))

    return metadata_selector_app


def create_app() -> FastAPI | None:
    app = None
    if config.multi_api_count > 1:
        app = FastAPI(
            title=config.api.title,
            description=config.api.description,
            root_path=config.api.url_prefix,
            separate_input_output_schemas=False,
        )
        if datagateway_api_enabled:
            app.mount(path=config.datagateway_api.extension, app=create_datagateway_app())
        if read_only_api_enabled:
            app.mount(path=config.read_only_api.extension, app=create_read_only_app())
        if search_api_enabled:
            app.mount(path=config.search_api.extension, app=create_search_api_app())
        if metadata_selector_api_enabled:
            app.mount(path=config.metadata_selector_api.extension, app=create_metadata_selector_app())

    elif datagateway_api_enabled:
        app = create_datagateway_app()
        app.root_path = f"{config.api.url_prefix}{config.datagateway_api.extension}"

    elif read_only_api_enabled:
        app = create_read_only_app()
        app.root_path = f"{config.api.url_prefix}{config.read_only_api.extension}"

    elif search_api_enabled:
        app = create_search_api_app()
        app.root_path = f"{config.api.url_prefix}{config.search_api.extension}"

    elif metadata_selector_api_enabled:
        app = create_metadata_selector_app()
        app.root_path = f"{config.api.url_prefix}{config.metadata_selector_api.extension}"

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "datagateway_api.main:app",
        host=config.api.host,
        port=config.api.port,
        reload=config.api.reload,
        log_config=LOGGING_CONFIG_FILE_PATH,
    )  # pragma: no cover
