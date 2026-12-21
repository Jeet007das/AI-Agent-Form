"""Typed application errors and the shared error envelope.

Every error response has the shape
`{"error": {"code", "message", "correlation_id", "retryable", "details"}}`.
Messages are safe to show to users; stack traces stay in server logs.
"""

from __future__ import annotations

import logging
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id_var

log = logging.getLogger(__name__)


class ErrorCode:
    VALIDATION_FAILED = "VALIDATION_FAILED"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    FORM_NOT_FOUND = "FORM_NOT_FOUND"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_SUBMITTED = "SESSION_SUBMITTED"
    TURN_IN_PROGRESS = "TURN_IN_PROGRESS"
    PATCH_STALE = "PATCH_STALE"
    PATCH_PENDING = "PATCH_PENDING"
    PATCH_NOT_PENDING = "PATCH_NOT_PENDING"
    CONFIRMATION_NOT_ALLOWED = "CONFIRMATION_NOT_ALLOWED"
    ALREADY_SUBMITTED = "ALREADY_SUBMITTED"
    RATE_LIMITED = "RATE_LIMITED"
    REQUEST_TOO_LARGE = "REQUEST_TOO_LARGE"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    LLM_MALFORMED_OUTPUT = "LLM_MALFORMED_OUTPUT"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.details = details or {}


def not_found(code: str = ErrorCode.NOT_FOUND, what: str = "resource") -> AppError:
    return AppError(code, f"The {what} was not found.", status_code=404)


def error_payload(code: str, message: str, *, retryable: bool = False, details: dict[str, Any] | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "correlation_id": correlation_id_var.get() or None,
            "retryable": retryable,
            "details": details or {},
        }
    }


def _response(status: int, payload: dict, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content=payload, headers=headers)


def _is_db_outage(exc: Exception) -> bool:
    if isinstance(exc, OperationalError | psycopg.OperationalError):
        return True
    return isinstance(exc, DBAPIError) and exc.connection_invalidated


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        headers = {}
        if exc.code == ErrorCode.RATE_LIMITED and "retry_after_seconds" in exc.details:
            headers["Retry-After"] = str(exc.details["retry_after_seconds"])
        return _response(
            exc.status_code,
            error_payload(exc.code, exc.message, retryable=exc.retryable, details=exc.details),
            headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Echo locations and messages only, never the submitted values.
        problems = [
            {"loc": [str(p) for p in err.get("loc", [])], "msg": err.get("msg", "invalid")} for err in exc.errors()
        ]
        return _response(
            422,
            error_payload(ErrorCode.VALIDATION_FAILED, "The request is not valid.", details={"problems": problems}),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {401: ErrorCode.UNAUTHORIZED, 403: ErrorCode.FORBIDDEN, 404: ErrorCode.NOT_FOUND}.get(
            exc.status_code, "HTTP_ERROR"
        )
        message = exc.detail if isinstance(exc.detail, str) else "The request could not be completed."
        return _response(exc.status_code, error_payload(code, message))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        if _is_db_outage(exc):
            log.error("database unavailable: %s", type(exc).__name__)
            return _response(
                503,
                error_payload(
                    ErrorCode.SERVICE_UNAVAILABLE,
                    "The service is temporarily unavailable. Nothing was saved; please try again.",
                    retryable=True,
                ),
            )
        log.exception("unhandled error")
        return _response(
            500, error_payload(ErrorCode.INTERNAL_ERROR, "Something went wrong on our side.", retryable=False)
        )
