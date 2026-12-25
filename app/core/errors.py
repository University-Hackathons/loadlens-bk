from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException

# Public wire values must remain stable across Python releases and translations.
CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "request_entity_too_large",
    422: "unprocessable_entity",
    429: "too_many_requests",
    500: "internal_server_error",
    503: "service_unavailable",
}


class ErrorResponse(BaseModel):
    code: str
    request_id: str


def error_response(
    request: Request, status: int, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    code = CODES.get(status, "request_failed")
    error = ErrorResponse(code=code, request_id=request.state.request_id)
    return JSONResponse(error.model_dump(), status_code=status, headers=headers)


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(IntegrityError)
    async def policy_conflict(request: Request, exc: IntegrityError) -> JSONResponse:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in {"last_admin", "account_capacity", "coach_capacity"}:
            return error_response(request, 409)
        raise exc

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error_response(request, exc.status_code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(request, 422)
