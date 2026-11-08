from __future__ import annotations

from datetime import datetime, timezone
import uuid

from sqlalchemy import (JSON, CheckConstraint, DateTime, ForeignKey, Integer, BigInteger, Boolean,
                        String, Text, UniqueConstraint, event)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def uuid_text() -> str:
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    display_name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    role: Mapped[str] = mapped_column(String(20), default="user", index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    invites: Mapped[list["Invite"]] = relationship(back_populates="user")
    devices: Mapped[list["DeviceSession"]] = relationship(back_populates="user")
    jobs: Mapped[list["Job"]] = relationship(back_populates="user")


class Invite(Base):
    __tablename__ = "invites"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(String(200))

    user: Mapped[User] = relationship(back_populates="invites")


class DeviceSession(Base):
    __tablename__ = "device_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_label: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    user: Mapped[User] = relationship(back_populates="devices")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    result_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="jobs")


class TranscriptionJobDetail(Base):
    __tablename__ = "transcription_job_details"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_transcription_user_key"),
    )

    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    input_sha256: Mapped[str] = mapped_column(String(64))
    input_size: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(100))
    language: Mapped[str | None] = mapped_column(String(20))
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    reservation_id: Mapped[str] = mapped_column(ForeignKey("credit_reservations.id"), index=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    usage_json: Mapped[dict | None] = mapped_column(JSON)
    pricing_json: Mapped[dict | None] = mapped_column(JSON)
    failure_category: Mapped[str | None] = mapped_column(String(50))
    failure_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReasoningJobDetail(Base):
    __tablename__ = 'reasoning_job_details'
    __table_args__ = (UniqueConstraint('user_id', 'idempotency_key', name='uq_reasoning_user_key'),)

    job_id: Mapped[str] = mapped_column(ForeignKey('jobs.id'), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    task_type: Mapped[str] = mapped_column(String(50))
    schema_version: Mapped[str] = mapped_column(String(60))
    provider: Mapped[str] = mapped_column(String(30), default='openai')
    model: Mapped[str] = mapped_column(String(100))
    provider_model: Mapped[str | None] = mapped_column(String(100))
    reservation_id: Mapped[str] = mapped_column(ForeignKey('credit_reservations.id'), index=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    usage_json: Mapped[dict | None] = mapped_column(JSON)
    pricing_json: Mapped[dict] = mapped_column(JSON)
    image_count: Mapped[int] = mapped_column(Integer, default=0)
    input_bytes: Mapped[int] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_category: Mapped[str | None] = mapped_column(String(60))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class CreditReservation(Base):
    __tablename__ = "credit_reservations"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_credit_reservation_user_key"),
        UniqueConstraint("user_id", "settlement_key", name="uq_credit_settlement_user_key"),
        UniqueConstraint("user_id", "release_key", name="uq_credit_release_user_key"),
        CheckConstraint("amount_reserved > 0", name="ck_credit_reservation_positive"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount_reserved: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    related_job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    settlement_key: Mapped[str | None] = mapped_column(String(200))
    settlement_fingerprint: Mapped[str | None] = mapped_column(String(64))
    amount_settled: Mapped[int | None] = mapped_column(Integer)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_key: Mapped[str | None] = mapped_column(String(200))
    release_fingerprint: Mapped[str | None] = mapped_column(String(64))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CreditLedgerEntry(Base):
    __tablename__ = "credit_ledger_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_credit_ledger_user_key"),
        CheckConstraint("amount != 0", name="ck_credit_ledger_nonzero"),
        CheckConstraint("status = 'posted'", name="ck_credit_ledger_posted"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_text)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    entry_type: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="posted", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    related_job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    reservation_id: Mapped[str | None] = mapped_column(ForeignKey("credit_reservations.id"), index=True)
    related_entry_id: Mapped[str | None] = mapped_column(ForeignKey("credit_ledger_entries.id"), index=True)
    note: Mapped[str | None] = mapped_column(String(1000))
    metadata_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    created_by: Mapped[str | None] = mapped_column(String(200))


class AIJobExecution(Base):
    """One durable dispatch fence/receipt per paid job; never stores provider inputs."""
    __tablename__ = 'ai_job_executions'
    __table_args__ = (
        CheckConstraint("phase IN ('reserved','running','measured','completed','known_failed','needs_reconciliation','resolved')", name='ck_ai_execution_phase'),
        CheckConstraint('measured_credits IS NULL OR measured_credits >= 0', name='ck_ai_measurement_nonnegative'),
    )
    job_id: Mapped[str] = mapped_column(ForeignKey('jobs.id'), primary_key=True)
    reservation_id: Mapped[str] = mapped_column(ForeignKey('credit_reservations.id'), unique=True)
    phase: Mapped[str] = mapped_column(String(30), index=True)
    claim_token: Mapped[str | None] = mapped_column(String(36))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    measured_credits: Mapped[int | None] = mapped_column(BigInteger)
    usage_json: Mapped[dict | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIJobResolution(Base):
    """Append-only operator decision; one resolution per execution, never guessed usage."""
    __tablename__ = 'ai_job_resolutions'
    __table_args__ = (
        CheckConstraint("decision IN ('settle','release','waive_uncertain')", name='ck_ai_resolution_decision'),
        CheckConstraint("charged_credits >= 0 AND (decision = 'settle' OR charged_credits = 0)", name='ck_ai_resolution_amount'),
        CheckConstraint("(decision = 'waive_uncertain' AND calculated_credits IS NULL AND waived_credits IS NULL) OR (decision != 'waive_uncertain' AND calculated_credits IS NOT NULL AND waived_credits IS NOT NULL AND calculated_credits >= charged_credits AND waived_credits = calculated_credits - charged_credits)", name='ck_ai_resolution_cap'),
    )
    job_id: Mapped[str] = mapped_column(ForeignKey('ai_job_executions.job_id'), primary_key=True)
    reference: Mapped[str] = mapped_column(String(160), unique=True)
    decision: Mapped[str] = mapped_column(String(20))
    charged_credits: Mapped[int] = mapped_column(Integer)
    calculated_credits: Mapped[int | None] = mapped_column(BigInteger)
    waived_credits: Mapped[int | None] = mapped_column(BigInteger)
    cap_to_reservation: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(String(1000))
    evidence_reference: Mapped[str] = mapped_column(String(200))
    evidence_kind: Mapped[str] = mapped_column(String(40))
    usage_basis: Mapped[str] = mapped_column(String(1000))
    usage_json: Mapped[dict | None] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


@event.listens_for(AIJobResolution, 'before_update')
@event.listens_for(AIJobResolution, 'before_delete')
def _resolution_mutation_forbidden(_mapper, _connection, _target):
    raise ValueError('AI reconciliation decisions are immutable')


@event.listens_for(AIJobResolution.__table__, 'after_create')
def _resolution_database_guards(_table, connection, **_kwargs):
    from .audit_guards import install_resolution_guards
    install_resolution_guards(connection)


@event.listens_for(CreditLedgerEntry, "before_update")
def _ledger_update_forbidden(_mapper, _connection, _target):
    raise ValueError("Posted credit ledger entries are immutable")


@event.listens_for(CreditLedgerEntry, "before_delete")
def _ledger_delete_forbidden(_mapper, _connection, _target):
    raise ValueError("Posted credit ledger entries are immutable")
