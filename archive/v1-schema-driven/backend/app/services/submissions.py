"""Idempotent submission, shared by the confirm endpoint and the graph's idempotent_submit node."""

from __future__ import annotations

import base64
import uuid
from typing import TYPE_CHECKING

from app.core.errors import AppError, ErrorCode
from app.form_engine.validators import submission_payload, validate_draft
from app.persistence.models import AssistantSession, Submission

if TYPE_CHECKING:
    from app.graph.state import GraphDeps


def _reference(submission_id: uuid.UUID) -> str:
    return "PRJ-" + base64.b32encode(submission_id.bytes[:5]).decode().rstrip("=")


async def submit(
    deps: GraphDeps, session: AssistantSession, idempotency_key: str, revision: int
) -> tuple[Submission, bool]:
    """Returns (submission, created). Replays the original result for a repeated key."""
    existing = await deps.store.get_submission(session.session_id)
    if existing is not None:
        if existing.idempotency_key == idempotency_key:
            return existing, False
        raise AppError(
            ErrorCode.ALREADY_SUBMITTED,
            "This form was already submitted.",
            status_code=409,
            details={"reference": existing.result.get("reference")},
        )
    schema = deps.forms.get(session.form_id, session.schema_version)
    draft = await deps.store.get_draft(session.session_id)
    if draft.revision != revision:
        raise AppError(
            ErrorCode.PATCH_STALE,
            "The form changed after you opened the review. Review it again.",
            status_code=409,
            retryable=True,
            details={"expected_revision": revision, "actual_revision": draft.revision},
        )
    report = validate_draft(schema, draft.values_json, deps.options, deps.settings.max_table_rows)
    if not report.valid:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            "The form still has problems to fix before it can be submitted.",
            status_code=422,
            details=report.to_dict(),
        )
    submission_id = uuid.uuid4()
    submission, created = await deps.store.insert_submission(
        session,
        idempotency_key,
        submission_payload(schema, draft.values_json),
        {"reference": _reference(submission_id), "revision": draft.revision},
    )
    if created:
        reference = submission.result["reference"]
        await deps.store.audit(
            session,
            f"user:{session.user_id}",
            "submitted",
            {"submission_id": str(submission.submission_id), "revision": draft.revision},
        )
        message, _ = await deps.store.add_message(session, "assistant", f"Submitted. Your reference is {reference}.")
        await deps.events.publish(
            session.session_id,
            "assistant_message",
            {
                "message_id": str(message.message_id),
                "role": "assistant",
                "content": message.content,
                "created_at": message.created_at.isoformat() if message.created_at else None,
            },
        )
        await deps.events.publish(
            session.session_id,
            "submitted",
            {
                "submission_id": str(submission.submission_id),
                "reference": reference,
                "submitted_at": submission.created_at.isoformat() if submission.created_at else None,
            },
        )
        await deps.events.publish(session.session_id, "status", {"state": "idle"})
        await deps.events.publish(session.session_id, "done", {})
    return submission, created
