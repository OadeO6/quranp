"""Every error as an RFC 9457 problem. The one place that knows which HTTP status fits."""

from collections.abc import Sequence
from http import HTTPStatus

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from quranp_backend.platform import errors

_LOG = structlog.stdlib.get_logger(__name__)

CALLER_HUNG_UP = 499
"""No official status fits; this one is known from nginx."""

_STATUS: dict[type[errors.OperationError], HTTPStatus] = {
    errors.InvalidError: HTTPStatus.BAD_REQUEST,
    errors.UnauthorizedError: HTTPStatus.UNAUTHORIZED,
    errors.ForbiddenError: HTTPStatus.FORBIDDEN,
    errors.NotFoundError: HTTPStatus.NOT_FOUND,
    errors.ConflictError: HTTPStatus.CONFLICT,
    errors.TooLargeError: HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
    errors.KeyReusedError: HTTPStatus.UNPROCESSABLE_ENTITY,
    errors.UnavailableError: HTTPStatus.SERVICE_UNAVAILABLE,
}


class FieldProblem(BaseModel):
    """What is wrong with one field."""

    field: str
    problem: str


class Problem(BaseModel):
    """An error. Decide by `code`; the texts are for people and may change."""

    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str | None = None
    fields: list[FieldProblem] | None = None


def problem_response(
    status: int,
    code: str,
    detail: str | None = None,
    *,
    fields: Sequence[FieldProblem] | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    """Answer with a problem."""
    problem = Problem(
        title=HTTPStatus(status).phrase,
        status=status,
        code=code,
        detail=detail,
        fields=list(fields) if fields else None,
    )
    return Response(
        problem.model_dump_json(exclude_none=True),
        status_code=status,
        media_type="application/problem+json",
        headers=headers,
    )


async def _operation_error(_request: Request, error: Exception) -> Response:
    assert isinstance(error, errors.OperationError)  # noqa: S101  # it is registered for these
    status = _STATUS[type(error)]
    if status == HTTPStatus.SERVICE_UNAVAILABLE:
        return _try_again(error)
    headers = {"WWW-Authenticate": "Bearer"} if status == HTTPStatus.UNAUTHORIZED else None
    return problem_response(status, error.code, error.detail, headers=headers)


def _try_again(error: Exception) -> Response:
    _LOG.warning("something we need is away", error=f"{type(error).__name__}: {error}")
    return problem_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        "unavailable",
        "try again in a moment",
        headers={"Retry-After": "2"},
    )


async def _invalid_message(_request: Request, error: Exception) -> Response:
    assert isinstance(error, RequestValidationError)  # noqa: S101  # it is registered for these
    fields = [
        FieldProblem(field=".".join(str(part) for part in found["loc"][1:]), problem=found["msg"])
        for found in error.errors()
    ]
    return problem_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "invalid",
        "the message isn't as it should be",
        fields=fields,
    )


async def _http_error(_request: Request, error: Exception) -> Response:
    """What the framework itself refuses: unknown paths, wrong methods."""
    assert isinstance(error, HTTPException)  # noqa: S101  # it is registered for these
    codes = {
        HTTPStatus.NOT_FOUND: "not_found",
        HTTPStatus.METHOD_NOT_ALLOWED: "method_not_allowed",
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE: "too_large",
    }
    code = codes.get(HTTPStatus(error.status_code), "invalid")
    headers = dict(error.headers) if error.headers else None
    return problem_response(error.status_code, code, headers=headers)


async def _unavailable(_request: Request, error: Exception) -> Response:
    """The database can't be asked, or doesn't answer in time."""
    if isinstance(error, DBAPIError) and not (
        error.connection_invalidated or isinstance(error, OperationalError)
    ):
        raise error
    return _try_again(error)


async def _hung_up(_request: Request, _error: Exception) -> Response:
    """The caller is gone, in the middle of their message. Nobody gets this answer."""
    return Response(status_code=CALLER_HUNG_UP)


async def _unexpected(_request: Request, error: Exception) -> Response:
    """A fault of ours. The caller learns nothing about it."""
    _LOG.error("a call failed", exc_info=error)
    return problem_response(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error")


def answer_errors(app: FastAPI) -> None:
    """Turn every error of an app into a problem."""
    for kind in _STATUS:
        app.add_exception_handler(kind, _operation_error)
    app.add_exception_handler(RequestValidationError, _invalid_message)
    app.add_exception_handler(HTTPException, _http_error)
    for unavailable in (DBAPIError, PoolTimeoutError, TimeoutError):
        app.add_exception_handler(unavailable, _unavailable)
    app.add_exception_handler(ClientDisconnect, _hung_up)
    app.add_exception_handler(Exception, _unexpected)
