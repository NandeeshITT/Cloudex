"""Turns every error into: {"error": {"code": "...", "message": "..."}}"""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException

from app.domain.errors import (
    AppError,
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleViolationError,
)

logger = logging.getLogger("cloudex")

_STATUS_BY_ERROR: dict[type[AppError], HTTPStatus] = {
    AuthenticationError: HTTPStatus.UNAUTHORIZED,
    PermissionDeniedError: HTTPStatus.FORBIDDEN,
    NotFoundError: HTTPStatus.NOT_FOUND,
    ConflictError: HTTPStatus.CONFLICT,
    RuleViolationError: HTTPStatus.UNPROCESSABLE_ENTITY,
}


def _build_error_response(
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
    return _build_error_response(status, error.code, error.message, headers)


def _handle_validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    # Names the field and the problem, but never repeats the value (it may be a
    # password). The first part of "loc" is only "body", "query" or "path".
    problems = [_describe_validation_problem(problem) for problem in error.errors()]
    return _build_error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY, "VALIDATION_ERROR", "; ".join(problems)
    )


def _describe_validation_problem(problem: dict) -> str:
    if problem.get("type") == "json_invalid":
        # Pydantic reports a character position here, which means nothing to a user.
        return "request body: the JSON is not valid"
    return f"{'.'.join(str(part) for part in problem['loc'][1:]) or 'request'}: {problem['msg']}"


def _handle_http_error(_: Request, error: HTTPException) -> JSONResponse:
    code = HTTPStatus(error.status_code).name
    return _build_error_response(
        error.status_code, code, str(error.detail), dict(error.headers or {})
    )


def _handle_database_unavailable(request: Request, error: OperationalError) -> JSONResponse:
    # Usually the database is down or unreachable: a temporary problem, so 503.
    logger.error("Database unavailable during %s %s", request.method, request.url.path, exc_info=error)
    return _build_error_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        "SERVICE_UNAVAILABLE",
        "The database is not reachable. Please try again shortly.",
    )


def _handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    # The full details go to the server log, for whoever investigates; the
    # client only learns that something went wrong.
    logger.error("Unexpected error during %s %s", request.method, request.url.path, exc_info=error)
    return _build_error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR, "INTERNAL_ERROR", "Something went wrong"
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(OperationalError, _handle_database_unavailable)
    app.add_exception_handler(Exception, _handle_unexpected_error)
