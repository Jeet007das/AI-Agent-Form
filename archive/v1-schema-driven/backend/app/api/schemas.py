"""HTTP request/response contracts. Exported to contracts/openapi.json and used to generate frontend types."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.form_engine.patch import FormPatch
from app.form_engine.schema import ID_PATTERN


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorBody(BaseModel):
    code: str
    message: str
    correlation_id: str | None = None
    retryable: bool = False
    details: dict[str, Any] = {}


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class CreateSessionRequest(_Request):
    form_id: str = Field(pattern=ID_PATTERN)


class SessionCreated(BaseModel):
    session_id: str
    form_id: str
    schema_version: str
    revision: int
    status: str


class SelectedOption(_Request):
    clarification_id: str = Field(max_length=64)
    value: str = Field(max_length=500)


class TurnRequest(_Request):
    message: str = Field(min_length=1, max_length=100_000)
    client_message_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")
    selected_option: SelectedOption | None = None


class TurnAccepted(BaseModel):
    message_id: str
    status: Literal["accepted", "duplicate"]


class PatchAckRequest(_Request):
    patch_id: str = Field(max_length=64)
    applied: bool
    new_revision: int | None = Field(default=None, ge=0)
    reason: Literal["applied", "stale", "rejected", "invalid"]
    rejected_operations: list[int] = Field(default_factory=list, max_length=100)


class PatchAckResponse(BaseModel):
    patch_id: str
    status: str
    revision: int


class ValidationResult(BaseModel):
    valid: bool
    field_errors: dict[str, list[str]]
    row_errors: dict[str, dict[str, dict[str, list[str]]]]
    missing_required: list[str]
    rule_violations: list[dict[str, Any]]


class DraftUpdateRequest(_Request):
    base_revision: int = Field(ge=0)
    values: dict[str, Any]


class DraftResponse(BaseModel):
    revision: int
    values: dict[str, Any]
    validation: ValidationResult


class ConfirmRequest(_Request):
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{8,128}$")
    revision: int = Field(ge=0)


class SubmissionResult(BaseModel):
    submission_id: str
    status: str
    reference: str
    submitted_at: str | None
    idempotent_replay: bool = False


class MessageView(BaseModel):
    message_id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: str | None


class Clarification(BaseModel):
    clarification_id: str
    kind: str
    field_id: str
    column_id: str | None = None
    row_id: str | None = None
    label: str
    message: str = ""
    question: str
    options: list[dict[str, str]] = []


class ReviewLine(BaseModel):
    field_id: str
    label: str
    display: str
    rows: list[str] | None = None


class SessionView(BaseModel):
    session_id: str
    form_id: str
    schema_version: str
    status: str
    revision: int
    values: dict[str, Any]
    validation: ValidationResult
    messages: list[MessageView]
    pending_action: dict[str, Any] | None
    pending_patch: FormPatch | None
    clarification: Clarification | None
    review: list[ReviewLine] | None
    submission: SubmissionResult | None
    busy: bool
    last_event_id: int


class SseEvent(BaseModel):
    """One Server-Sent Event. `type` is the SSE event name; `data` is its JSON payload."""

    id: int
    type: Literal[
        "status",
        "assistant_message",
        "clarification",
        "patch_ready",
        "patch_applied",
        "patch_superseded",
        "review",
        "submitted",
        "error",
        "done",
    ]
    data: dict[str, Any]


class PatchReadyData(BaseModel):
    patch: FormPatch


class ReviewData(BaseModel):
    revision: int
    summary: list[ReviewLine]


class ReadinessCheck(BaseModel):
    ok: bool
    detail: str


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, ReadinessCheck]
