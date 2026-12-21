"""Repository for sessions, drafts, messages, patches, audit, submissions and SSE events."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError, ErrorCode
from app.core.logging import correlation_id_var
from app.core.security import Identity
from app.form_engine.schema import FormSchema
from app.persistence.models import (
    AssistantSession,
    AuditEvent,
    ChatMessage,
    FormDefinition,
    FormDraft,
    Patch,
    SessionEvent,
    Submission,
)


def _uuid(value: str | uuid.UUID) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        return None


def stale_error(expected: int, actual: int) -> AppError:
    return AppError(
        ErrorCode.PATCH_STALE,
        "The form changed while this update was prepared.",
        status_code=409,
        retryable=True,
        details={"expected_revision": expected, "actual_revision": actual},
    )


class Store:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sessionmaker

    # ---- forms ----
    async def seed_forms(self, forms: list[FormSchema]) -> None:
        async with self._sm.begin() as db:
            for form in forms:
                stmt = pg_insert(FormDefinition).values(
                    form_id=form.form_id,
                    version=form.version,
                    schema_json=form.model_dump(mode="json"),
                    status="active",
                )
                await db.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["form_id", "version"],
                        set_={"schema_json": stmt.excluded.schema_json, "updated_at": func.now()},
                    )
                )

    # ---- sessions ----
    async def create_session(self, identity: Identity, schema: FormSchema, ttl_days: int) -> AssistantSession:
        async with self._sm.begin() as db:
            session = AssistantSession(
                session_id=uuid.uuid4(),
                tenant_id=identity.tenant_id,
                user_id=identity.user_id,
                form_id=schema.form_id,
                schema_version=schema.version,
                status="active",
                current_revision=0,
                expires_at=datetime.now(UTC) + timedelta(days=ttl_days),
            )
            db.add(session)
            await db.flush()
            db.add(
                FormDraft(
                    session_id=session.session_id,
                    tenant_id=identity.tenant_id,
                    revision=0,
                    values_json=schema.initial_values(),
                    validation_json={},
                    updated_by="system",
                )
            )
        return session

    async def get_session(self, session_id: str | uuid.UUID) -> AssistantSession | None:
        sid = _uuid(session_id)
        if sid is None:
            return None
        async with self._sm() as db:
            return await db.get(AssistantSession, sid)

    async def get_owned_session(self, session_id: str, identity: Identity) -> AssistantSession:
        """Ownership check on every route. Someone else's session looks exactly like a missing one."""
        session = await self.get_session(session_id)
        if session is None or session.tenant_id != identity.tenant_id or session.user_id != identity.user_id:
            raise AppError(ErrorCode.SESSION_NOT_FOUND, "That session was not found.", status_code=404)
        if session.status == "active" and session.expires_at < datetime.now(UTC):
            raise AppError(ErrorCode.SESSION_NOT_FOUND, "That session has expired.", status_code=404)
        return session

    async def set_pending_action(self, session_id: uuid.UUID, action: dict[str, Any] | None) -> None:
        async with self._sm.begin() as db:
            await db.execute(
                update(AssistantSession).where(AssistantSession.session_id == session_id).values(pending_action=action)
            )

    async def set_status(self, session_id: uuid.UUID, status: str) -> None:
        async with self._sm.begin() as db:
            await db.execute(
                update(AssistantSession).where(AssistantSession.session_id == session_id).values(status=status)
            )

    # ---- drafts ----
    async def get_draft(self, session_id: uuid.UUID) -> FormDraft:
        async with self._sm() as db:
            draft = await db.scalar(
                select(FormDraft).where(FormDraft.session_id == session_id).order_by(FormDraft.revision.desc()).limit(1)
            )
        if draft is None:
            raise AppError(ErrorCode.SESSION_NOT_FOUND, "That session has no draft.", status_code=404)
        return draft

    async def save_draft(
        self,
        session_id: uuid.UUID,
        base_revision: int,
        values: dict[str, Any],
        updated_by: str,
        validation: dict[str, Any],
    ) -> FormDraft:
        """Optimistic concurrency: only succeeds when `base_revision` is still the current revision."""
        async with self._sm.begin() as db:
            session = await db.scalar(
                select(AssistantSession).where(AssistantSession.session_id == session_id).with_for_update()
            )
            if session is None:
                raise AppError(ErrorCode.SESSION_NOT_FOUND, "That session was not found.", status_code=404)
            if session.current_revision != base_revision:
                raise stale_error(base_revision, session.current_revision)
            draft = FormDraft(
                session_id=session_id,
                tenant_id=session.tenant_id,
                revision=base_revision + 1,
                values_json=values,
                validation_json=validation,
                updated_by=updated_by,
            )
            db.add(draft)
            session.current_revision = base_revision + 1
        return draft

    # ---- chat ----
    async def add_message(
        self,
        session: AssistantSession,
        role: str,
        content: str,
        client_message_id: str | None = None,
    ) -> tuple[ChatMessage, bool]:
        """Returns (message, created). A repeated client_message_id returns the original message."""
        message = ChatMessage(
            message_id=uuid.uuid4(),
            session_id=session.session_id,
            tenant_id=session.tenant_id,
            role=role,
            content=content,
            client_message_id=client_message_id,
            correlation_id=correlation_id_var.get() or None,
        )
        try:
            async with self._sm.begin() as db:
                db.add(message)
        except IntegrityError:
            async with self._sm() as db:
                existing = await db.scalar(
                    select(ChatMessage).where(
                        ChatMessage.session_id == session.session_id,
                        ChatMessage.client_message_id == client_message_id,
                    )
                )
            if existing is None:
                raise
            return existing, False
        return message, True

    async def list_messages(self, session_id: uuid.UUID, limit: int = 200) -> list[ChatMessage]:
        async with self._sm() as db:
            rows = await db.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at.desc())
                .limit(limit)
            )
            return list(reversed(rows.all()))

    # ---- patches ----
    async def insert_patch(self, session: AssistantSession, patch_json: dict[str, Any]) -> None:
        async with self._sm.begin() as db:
            await db.execute(
                update(Patch)
                .where(Patch.session_id == session.session_id, Patch.status == "pending")
                .values(status="superseded")
            )
            db.add(
                Patch(
                    patch_id=uuid.UUID(patch_json["patch_id"]),
                    session_id=session.session_id,
                    tenant_id=session.tenant_id,
                    base_revision=patch_json["base_revision"],
                    patch_json=patch_json,
                    status="pending",
                )
            )

    async def get_patch(self, patch_id: str | uuid.UUID) -> Patch | None:
        pid = _uuid(patch_id)
        if pid is None:
            return None
        async with self._sm() as db:
            return await db.get(Patch, pid)

    async def set_patch_status(self, patch_id: str, status: str, applied_revision: int | None = None) -> None:
        async with self._sm.begin() as db:
            await db.execute(
                update(Patch)
                .where(Patch.patch_id == uuid.UUID(patch_id))
                .values(status=status, applied_revision=applied_revision)
            )

    # ---- audit ----
    async def audit(self, session: AssistantSession, actor: str, event_type: str, payload: dict[str, Any]) -> None:
        async with self._sm.begin() as db:
            db.add(
                AuditEvent(
                    session_id=session.session_id,
                    tenant_id=session.tenant_id,
                    actor=actor,
                    event_type=event_type,
                    redacted_payload=payload,
                    correlation_id=correlation_id_var.get() or None,
                )
            )

    async def audit_events(self, session_id: uuid.UUID) -> list[AuditEvent]:
        async with self._sm() as db:
            rows = await db.scalars(
                select(AuditEvent).where(AuditEvent.session_id == session_id).order_by(AuditEvent.created_at)
            )
            return list(rows.all())

    # ---- submissions ----
    async def get_submission(self, session_id: uuid.UUID) -> Submission | None:
        async with self._sm() as db:
            return await db.scalar(select(Submission).where(Submission.session_id == session_id))

    async def insert_submission(
        self,
        session: AssistantSession,
        idempotency_key: str,
        payload: dict[str, Any],
        result: dict[str, Any],
    ) -> tuple[Submission, bool]:
        """Exactly one submission per session; a duplicate returns the original row."""
        submission = Submission(
            submission_id=uuid.uuid4(),
            session_id=session.session_id,
            tenant_id=session.tenant_id,
            idempotency_key=idempotency_key,
            payload=payload,
            status="accepted",
            result=result,
        )
        try:
            async with self._sm.begin() as db:
                db.add(submission)
                await db.execute(
                    update(AssistantSession)
                    .where(AssistantSession.session_id == session.session_id)
                    .values(status="submitted", pending_action=None)
                )
        except IntegrityError:
            existing = await self.get_submission(session.session_id)
            if existing is None:
                raise AppError(
                    ErrorCode.ALREADY_SUBMITTED, "That confirmation key was already used.", status_code=409
                ) from None
            return existing, False
        return submission, True

    # ---- SSE events ----
    async def insert_event(self, session_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> int:
        async with self._sm.begin() as db:
            event = SessionEvent(session_id=session_id, event_type=event_type, payload=payload)
            db.add(event)
            await db.flush()
            return event.id

    async def events_after(self, session_id: uuid.UUID, after_id: int, limit: int = 500) -> list[SessionEvent]:
        async with self._sm() as db:
            rows = await db.scalars(
                select(SessionEvent)
                .where(SessionEvent.session_id == session_id, SessionEvent.id > after_id)
                .order_by(SessionEvent.id)
                .limit(limit)
            )
            return list(rows.all())

    async def last_event_id(self, session_id: uuid.UUID) -> int:
        async with self._sm() as db:
            value = await db.scalar(select(func.max(SessionEvent.id)).where(SessionEvent.session_id == session_id))
            return int(value or 0)

    async def ping(self) -> None:
        async with self._sm() as db:
            await db.execute(select(1))
