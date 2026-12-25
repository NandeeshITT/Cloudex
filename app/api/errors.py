"""Turns every error into: {"error": {"code": "...", "message": "..."}}"""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.domain.errors import (
    AppError,
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleViolationError,
)

_STATUS_BY_ERROR: dict[type[AppError], HTTPStatus] = {
    AuthenticationError: HTTPStatus.UNAUTHORIZED,
    PermissionDeniedError: HTTPStatus.FORBIDDEN,
    NotFoundError: HTTPStatus.NOT_FOUND,
    ConflictError: HTTPStatus.CONFLICT,
    RuleViolationError: HTTPStatus.UNPROCESSABLE_ENTITY,
}


def _error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


def _handle_app_error(_: Request, error: AppError) -> JSONResponse:
    status = _STATUS_BY_ERROR.get(type(error), HTTPStatus.BAD_REQUEST)
    headers = (
        {"WWW-Authenticate": "Bearer"} if status == HTTPStatus.UNAUTHORIZED else None
    )
    return _error_response(status, error.code, error.message, headers)


def _handle_validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    # Names the field and the problem, but never repeats the value (it may be a
    # password). The first part of "loc" is only "body", "query" or "path".
    problems = [
        f"{'.'.join(str(part) for part in item['loc'][1:]) or 'request'}: {item['msg']}"
        for item in error.errors()
    ]
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY, "VALIDATION_ERROR", "; ".join(problems)
    )


def _handle_http_error(_: Request, error: HTTPException) -> JSONResponse:
    code = HTTPStatus(error.status_code).name
    return _error_response(
        error.status_code, code, str(error.detail), dict(error.headers or {})
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Details go to the server log only, never to the client.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR, "INTERNAL_ERROR", "Something went wrong"
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
