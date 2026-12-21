"""Session routes: create/resume, chat turns, SSE events, patch acknowledgement, draft sync, validate, confirm."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import AppServices, get_services
from app.api.schemas import (
    Clarification,
    ConfirmRequest,
    CreateSessionRequest,
    DraftResponse,
    DraftUpdateRequest,
    ErrorEnvelope,
    MessageView,
    PatchAckRequest,
    PatchAckResponse,
    ReviewLine,
    SessionCreated,
    SessionView,
    SseEvent,
    SubmissionResult,
    TurnAccepted,
    TurnRequest,
    ValidationResult,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import session_id_var
from app.core.security import Identity, get_identity
from app.form_engine.patch import FormPatch
from app.form_engine.validators import check_draft_shape, validate_draft
from app.graph.nodes import review_lines
from app.persistence.models import AssistantSession, Submission
from app.services.submissions import submit

router = APIRouter(prefix="/api/v1", tags=["sessions"])

_ERRORS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorEnvelope} for code in (401, 404, 409, 422, 429, 503)}


async def _owned(svc: AppServices, session_id: str, identity: Identity) -> AssistantSession:
    session = await svc.store.get_owned_session(session_id, identity)
    session_id_var.set(str(session.session_id))
    return session


def _submission_view(submission: Submission, replay: bool = False) -> SubmissionResult:
    return SubmissionResult(
        submission_id=str(submission.submission_id),
        status=submission.status,
        reference=submission.result.get("reference", ""),
        submitted_at=submission.created_at.isoformat() if submission.created_at else None,
        idempotent_replay=replay,
    )


def _ensure_active(session: AssistantSession) -> None:
    if session.status == "submitted":
        raise AppError(ErrorCode.SESSION_SUBMITTED, "This form was already submitted.", status_code=409)


@router.post("/sessions", status_code=201, response_model=SessionCreated, responses=_ERRORS)
async def create_session(
    body: CreateSessionRequest,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> SessionCreated:
    svc.session_limiter.check(f"{identity.tenant_id}:{identity.user_id}")
    schema = svc.forms.latest(body.form_id)
    session = await svc.store.create_session(identity, schema, svc.settings.session_ttl_days)
    await svc.store.audit(
        session,
        f"user:{identity.user_id}",
        "session_created",
        {"form_id": schema.form_id, "schema_version": schema.version},
    )
    return SessionCreated(
        session_id=str(session.session_id),
        form_id=session.form_id,
        schema_version=session.schema_version,
        revision=0,
        status=session.status,
    )


@router.get("/sessions/{session_id}", response_model=SessionView, responses=_ERRORS)
async def get_session(
    session_id: str,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> SessionView:
    """Everything a client needs to resume: values, history and the action the assistant is waiting on."""
    session = await _owned(svc, session_id, identity)
    schema = svc.forms.get(session.form_id, session.schema_version)
    draft = await svc.store.get_draft(session.session_id)
    report = validate_draft(schema, draft.values_json, svc.options, svc.settings.max_table_rows)
    messages = await svc.store.list_messages(session.session_id)
    action = session.pending_action or {}
    pending_patch = None
    if action.get("type") == "patch":
        patch = await svc.store.get_patch(action["patch_id"])
        if patch is not None and patch.status == "pending":
            pending_patch = FormPatch.model_validate(patch.patch_json)
    clarification = (
        Clarification.model_validate({k: v for k, v in action.items() if k != "type"})
        if action.get("type") == "clarification"
        else None
    )
    review = (
        [ReviewLine.model_validate(line) for line in review_lines(schema, draft.values_json, svc.deps)]
        if action.get("type") == "review"
        else None
    )
    submission = await svc.store.get_submission(session.session_id)
    return SessionView(
        session_id=str(session.session_id),
        form_id=session.form_id,
        schema_version=session.schema_version,
        status=session.status,
        revision=draft.revision,
        values=draft.values_json,
        validation=ValidationResult.model_validate(report.to_dict()),
        messages=[
            MessageView(
                message_id=str(m.message_id),
                role=m.role,
                content=m.content,
                created_at=m.created_at.isoformat() if m.created_at else None,
            )
            for m in messages
        ],
        pending_action=session.pending_action,
        pending_patch=pending_patch,
        clarification=clarification,
        review=review,
        submission=_submission_view(submission) if submission else None,
        busy=svc.runner.is_busy(str(session.session_id)),
        last_event_id=await svc.store.last_event_id(session.session_id),
    )


@router.post("/sessions/{session_id}/turns", status_code=202, response_model=TurnAccepted, responses=_ERRORS)
async def post_turn(
    session_id: str,
    body: TurnRequest,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> TurnAccepted:
    """Saves the user's message, then processes it in the background. Progress arrives over SSE."""
    if len(body.message) > svc.settings.max_message_chars:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            f"Messages can be at most {svc.settings.max_message_chars} characters.",
            status_code=422,
        )
    session = await _owned(svc, session_id, identity)
    _ensure_active(session)
    svc.turn_limiter.check(f"{identity.tenant_id}:{identity.user_id}")
    action = session.pending_action or {}
    if body.selected_option is not None:
        if (
            action.get("type") != "clarification"
            or action.get("clarification_id") != body.selected_option.clarification_id
        ):
            raise AppError("CLARIFICATION_CLOSED", "That question is no longer open.", status_code=409)
        allowed = {o["value"] for o in action.get("options") or []}
        if allowed and body.selected_option.value not in allowed:
            raise AppError(ErrorCode.VALIDATION_FAILED, "That is not one of the offered answers.", status_code=422)

    sid = str(session.session_id)
    if not svc.runner.try_reserve(sid):
        raise AppError(
            ErrorCode.TURN_IN_PROGRESS,
            "I'm still working on your previous message.",
            status_code=409,
            retryable=True,
        )
    try:
        message, created = await svc.store.add_message(session, "user", body.message, body.client_message_id)
        if not created:
            svc.runner.release(sid)
            return TurnAccepted(message_id=str(message.message_id), status="duplicate")
        await svc.events.publish(session.session_id, "status", {"state": "processing", "detail": "Message received"})
    except BaseException:
        svc.runner.release(sid)
        raise
    svc.runner.start_turn(
        sid,
        {
            "type": "user_message",
            "message": body.message,
            "message_id": str(message.message_id),
            "selected_option": body.selected_option.model_dump() if body.selected_option else None,
        },
    )
    return TurnAccepted(message_id=str(message.message_id), status="accepted")


@router.get(
    "/sessions/{session_id}/events",
    responses={
        200: {"model": SseEvent, "description": "text/event-stream of SseEvent, or JSON list in poll mode"},
        **_ERRORS,
    },
)
async def session_events(
    session_id: str,
    request: Request,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    after: int = Query(default=0, ge=0),
    mode: Literal["stream", "poll"] = Query(default="stream"),
) -> Any:
    """SSE stream: status, assistant_message, clarification, patch_ready, patch_applied, review, submitted,
    error, done. Reconnect with Last-Event-ID (or ?after=) to replay missed events."""
    session = await _owned(svc, session_id, identity)
    start = int(last_event_id) if last_event_id and last_event_id.isdigit() else after
    if mode == "poll":
        rows = await svc.store.events_after(session.session_id, start)
        return JSONResponse([{"id": e.id, "type": e.event_type, "data": e.payload} for e in rows])

    sid = str(session.session_id)

    async def stream() -> AsyncIterator[str]:
        queue = svc.events.subscribe(sid)
        last = start
        idle = 0.0
        try:
            yield "retry: 3000\n\n"
            while True:
                for row in await svc.store.events_after(session.session_id, last):
                    yield f"id: {row.id}\nevent: {row.event_type}\ndata: {json.dumps(row.payload)}\n\n"
                    last = row.id
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=2.0)
                except TimeoutError:
                    idle += 2.0
                    if idle >= 15:
                        idle = 0
                        yield ": keep-alive\n\n"
                    continue
                idle = 0
                if event["id"] > last:
                    yield f"id: {event['id']}\nevent: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
                    last = event["id"]
        finally:
            svc.events.unsubscribe(sid, queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.post("/sessions/{session_id}/patch-ack", response_model=PatchAckResponse, responses=_ERRORS)
async def patch_ack(
    session_id: str,
    body: PatchAckRequest,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> PatchAckResponse:
    """Reports whether the browser applied a patch. The server then applies it to its own copy of the draft."""
    session = await _owned(svc, session_id, identity)
    patch = await svc.store.get_patch(body.patch_id)
    if patch is None or patch.session_id != session.session_id:
        raise AppError(ErrorCode.NOT_FOUND, "That update was not found.", status_code=404)
    sid = str(session.session_id)
    async with svc.runner.lock(sid):
        patch = await svc.store.get_patch(body.patch_id)
        assert patch is not None
        if patch.status != "pending":
            fresh = await svc.store.get_session(session.session_id)
            if patch.status == "applied" and body.applied:
                return PatchAckResponse(
                    patch_id=body.patch_id, status="applied", revision=fresh.current_revision if fresh else 0
                )
            raise AppError(
                ErrorCode.PATCH_NOT_PENDING,
                f"That update is already {patch.status}.",
                status_code=409,
                details={"status": patch.status},
            )
        waiting = await svc.runner.waiting_for(sid)
        if not waiting or waiting.get("waiting_for") != "patch_ack" or waiting.get("patch_id") != body.patch_id:
            raise AppError(
                ErrorCode.PATCH_NOT_PENDING, "The assistant is not waiting for that update.", status_code=409
            )
        await svc.runner.resume_locked(sid, {"type": "patch_ack", **body.model_dump()})
    patch = await svc.store.get_patch(body.patch_id)
    fresh = await svc.store.get_session(session.session_id)
    return PatchAckResponse(
        patch_id=body.patch_id,
        status=patch.status if patch else "unknown",
        revision=fresh.current_revision if fresh else 0,
    )


@router.put("/sessions/{session_id}/draft", response_model=DraftResponse, responses=_ERRORS)
async def update_draft(
    session_id: str,
    body: DraftUpdateRequest,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> DraftResponse:
    """Saves manual edits. Fails with PATCH_STALE when `base_revision` is no longer current."""
    session = await _owned(svc, session_id, identity)
    _ensure_active(session)
    schema = svc.forms.get(session.form_id, session.schema_version)
    problems = check_draft_shape(schema, body.values, svc.settings.max_table_rows)
    if problems:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            "The form data has the wrong shape.",
            status_code=422,
            details={"problems": problems[:20]},
        )
    previous = await svc.store.get_draft(session.session_id)
    values = {**schema.initial_values(), **body.values}
    report = validate_draft(schema, values, svc.options, svc.settings.max_table_rows)
    draft = await svc.store.save_draft(session.session_id, body.base_revision, values, "user", report.to_dict())
    changed = sorted(k for k in values if values.get(k) != previous.values_json.get(k))
    await svc.store.audit(
        session,
        f"user:{identity.user_id}",
        "draft_updated",
        {"revision": draft.revision, "changed_fields": changed},
    )
    return DraftResponse(
        revision=draft.revision, values=values, validation=ValidationResult.model_validate(report.to_dict())
    )


@router.post("/sessions/{session_id}/validate", response_model=ValidationResult, responses=_ERRORS)
async def validate_session(
    session_id: str,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> ValidationResult:
    """Authoritative validation of the saved draft, including missing required fields."""
    session = await _owned(svc, session_id, identity)
    schema = svc.forms.get(session.form_id, session.schema_version)
    draft = await svc.store.get_draft(session.session_id)
    report = validate_draft(schema, draft.values_json, svc.options, svc.settings.max_table_rows)
    return ValidationResult.model_validate(report.to_dict())


@router.post("/sessions/{session_id}/confirm", response_model=SubmissionResult, responses=_ERRORS)
async def confirm(
    session_id: str,
    body: ConfirmRequest,
    identity: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> SubmissionResult:
    """Explicit confirmation. Submits exactly once; repeating the same idempotency key returns the original."""
    session = await _owned(svc, session_id, identity)
    sid = str(session.session_id)
    existing = await svc.store.get_submission(session.session_id)
    if existing is not None and existing.idempotency_key == body.idempotency_key:
        return _submission_view(existing, replay=True)
    if svc.runner.is_busy(sid):
        raise AppError(
            ErrorCode.TURN_IN_PROGRESS,
            "Wait until I've finished with your last message.",
            status_code=409,
            retryable=True,
        )
    async with svc.runner.lock(sid):
        waiting = await svc.runner.waiting_for(sid)
        if waiting and waiting.get("waiting_for") == "patch_ack":
            raise AppError(ErrorCode.PATCH_PENDING, "Apply or reject the proposed change first.", status_code=409)
        submission, created = await submit(svc.deps, session, body.idempotency_key, body.revision)
        if waiting and waiting.get("waiting_for") in ("awaiting_input", "awaiting_confirmation"):
            await svc.runner.resume_locked(
                sid, {"type": "confirm", "idempotency_key": body.idempotency_key, "revision": body.revision}
            )
    return _submission_view(submission, replay=not created)
