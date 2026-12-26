import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPMethod
from time import perf_counter
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint

from app.api.dependencies.authentication import SupabaseVerifier
from app.api.v1.router import router
from app.core.config import Settings
from app.core.errors import ErrorResponse, error_response, install_handlers
from app.core.limits import AccountBudget, BodyLimit
from app.core.logging import configure_logging
from app.db.session import Database
from app.integrations.open_meteo import OpenMeteo

logger = logging.getLogger("loadlens")


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    started = perf_counter()
    request.state.request_id = uuid4().hex
    error_type = None
    try:
        response = await call_next(request)
    except Exception as exc:
        error_type = type(exc).__name__
        response = error_response(request, 500)

    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    logger.log(
        logging.ERROR if response.status_code >= 500 else logging.INFO,
        "request_completed",
        extra={
            "request_id": request.state.request_id,
            "method": request.method if request.method in HTTPMethod else "OTHER",
            "route": getattr(request.scope.get("route"), "path", None),
            "status": response.status_code,
            "duration_ms": round((perf_counter() - started) * 1000, 2),
            "error_type": error_type,
        },
    )
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(settings)
        app.state.database = database
        app.state.settings = settings
        client = httpx.Client(timeout=settings.weather_timeout_seconds, trust_env=False)
        app.state.weather = OpenMeteo(client, settings.weather_cache_seconds)
        app.state.account_budget = AccountBudget(settings.requests_per_minute)
        app.state.verifier = SupabaseVerifier(settings)
        logger.info("application_started")
        try:
            yield
        finally:
            client.close()
            database.engine.dispose()
            logger.info("application_stopped")

    app = FastAPI(
        title="LoadLens API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
        redoc_url=None,
        responses={
            413: {"model": ErrorResponse, "description": "Request too large"},
            429: {"model": ErrorResponse, "description": "Account request limit reached"},
            500: {"model": ErrorResponse, "description": "Internal server error"},
        },
    )
    install_handlers(app)
    app.add_middleware(BodyLimit, maximum=settings.max_request_bytes)
    app.middleware("http")(log_request)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Confirm-Deletion"],
        expose_headers=["X-Request-ID", "X-Total-Count", "Retry-After"],
    )
    app.include_router(router)
    return app
