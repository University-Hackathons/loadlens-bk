from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException


class ErrorResponse(BaseModel):
    code: str
    request_id: str


def error_response(
    request: Request, status: int, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    try:
        code = HTTPStatus(status).name.lower()
    except ValueError:
        code = "request_failed"
    error = ErrorResponse(code=code, request_id=request.state.request_id)
    return JSONResponse(error.model_dump(), status_code=status, headers=headers)


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error_response(request, exc.status_code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(request, 422)
