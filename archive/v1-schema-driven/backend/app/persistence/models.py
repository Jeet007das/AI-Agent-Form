"""SQLAlchemy models. UUID keys, UTC timestamps, tenant_id on every tenant-owned row."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _session_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("assistant_sessions.session_id", ondelete="CASCADE"), nullable=False
    )


class FormDefinition(Base):
    __tablename__ = "form_definitions"
    form_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(16), primary_key=True)
    schema_json: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AssistantSession(Base):
    __tablename__ = "assistant_sessions"
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[str] = mapped_column(String(128))
    form_id: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active")
    current_revision: Mapped[int] = mapped_column(Integer, default=0)
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(["form_id", "schema_version"], ["form_definitions.form_id", "form_definitions.version"]),
        Index("ix_sessions_owner_status", "tenant_id", "user_id", "status"),
        Index("ix_sessions_expires_at", "expires_at"),
    )


class FormDraft(Base):
    __tablename__ = "form_drafts"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = _session_fk()
    tenant_id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    values_json: Mapped[dict[str, Any]]
    validation_json: Mapped[dict[str, Any]]
    updated_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = _created()

    __table_args__ = (UniqueConstraint("session_id", "revision", name="uq_drafts_session_revision"),)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = _session_fk()
    tenant_id: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    client_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        Index("ix_messages_session_created", "session_id", "created_at"),
        UniqueConstraint("session_id", "client_message_id", name="uq_messages_client_id"),
    )


class Patch(Base):
    __tablename__ = "patches"
    patch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID] = _session_fk()
    tenant_id: Mapped[str] = mapped_column(String(128))
    base_revision: Mapped[int] = mapped_column(Integer)
    patch_json: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(16), default="pending")
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_patches_session_status", "session_id", "status"),)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = _session_fk()
    tenant_id: Mapped[str] = mapped_column(String(128))
    actor: Mapped[str] = mapped_column(String(160))
    event_type: Mapped[str] = mapped_column(String(64))
    redacted_payload: Mapped[dict[str, Any]]
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (Index("ix_audit_session_created", "session_id", "created_at"),)


class Submission(Base):
    __tablename__ = "submissions"
    submission_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = _session_fk()
    tenant_id: Mapped[str] = mapped_column(String(128))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        UniqueConstraint("session_id", name="uq_submissions_session"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_submissions_idempotency"),
    )


class SessionEvent(Base):
    """Every SSE event, persisted so a reconnecting client can replay what it missed."""

    __tablename__ = "session_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = _session_fk()
    event_type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _created()

    __table_args__ = (Index("ix_events_session_id", "session_id", "id"),)
