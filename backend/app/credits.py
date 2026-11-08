from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy import func, or_, select, text

from .models import CreditLedgerEntry, CreditReservation, User, utcnow


PROMOTIONAL = "PROMOTIONAL"
MANUAL_PURCHASE = "MANUAL_PURCHASE"
USAGE = "USAGE"
REFUND = "REFUND"
ADMIN_ADJUSTMENT = "ADMIN_ADJUSTMENT"
CHARGEBACK_REVERSAL = "CHARGEBACK_REVERSAL"
ENTRY_TYPES = {PROMOTIONAL, MANUAL_PURCHASE, USAGE, REFUND,
               ADMIN_ADJUSTMENT, CHARGEBACK_REVERSAL}


class CreditError(RuntimeError):
    code = "credit_error"


class CreditNotFound(CreditError):
    code = "not_found"


class IdempotencyConflict(CreditError):
    code = "idempotency_conflict"


class InsufficientCredits(CreditError):
    code = "insufficient_credits"


class InvalidCreditOperation(CreditError):
    code = "invalid_credit_operation"


@dataclass(frozen=True)
class CreditBalance:
    posted: int
    reserved: int
    available: int


def _fingerprint(**values) -> str:
    body = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _begin_credit_write(session) -> None:
    """Acquire the strongest practical per-operation write boundary.

    SQLite's BEGIN IMMEDIATE serializes credit writers. PostgreSQL locks the
    owning user row in _lock_user and permits unrelated users concurrently.
    """
    if session.bind.dialect.name == "sqlite":
        connection = session.connection()
        if not connection.connection.driver_connection.in_transaction:
            session.execute(text("BEGIN IMMEDIATE"))


def _lock_user(session, user_id: str) -> User:
    query = select(User).where(User.id == user_id)
    if session.bind.dialect.name != "sqlite":
        query = query.with_for_update()
    user = session.scalar(query)
    if user is None:
        raise CreditNotFound("User not found")
    return user


def _validate_entry(entry_type: str, amount: int, note: str | None) -> None:
    if entry_type not in ENTRY_TYPES or isinstance(amount, bool) or not isinstance(amount, int) or amount == 0:
        raise InvalidCreditOperation("A non-zero integer amount and supported entry type are required")
    if entry_type in {PROMOTIONAL, MANUAL_PURCHASE, REFUND} and amount <= 0:
        raise InvalidCreditOperation("This entry type requires a positive amount")
    if entry_type in {USAGE, CHARGEBACK_REVERSAL} and amount >= 0:
        raise InvalidCreditOperation("This entry type requires a negative amount")
    if entry_type in {REFUND, ADMIN_ADJUSTMENT, CHARGEBACK_REVERSAL} and not (note or "").strip():
        raise InvalidCreditOperation("A reason is required for corrective credit entries")


def _append_locked(session, *, user_id: str, amount: int, entry_type: str,
                   idempotency_key: str, note: str | None = None,
                   created_by: str | None = None, related_job_id: str | None = None,
                   reservation_id: str | None = None, related_entry_id: str | None = None,
                   metadata: dict | None = None) -> CreditLedgerEntry:
    _validate_entry(entry_type, amount, note)
    if not idempotency_key or len(idempotency_key) > 200:
        raise InvalidCreditOperation("A bounded idempotency key is required")
    fingerprint = _fingerprint(amount=amount, entry_type=entry_type, note=note or None,
                               related_job_id=related_job_id, reservation_id=reservation_id,
                               related_entry_id=related_entry_id, metadata=metadata)
    existing = session.scalar(select(CreditLedgerEntry).where(
        CreditLedgerEntry.user_id == user_id,
        CreditLedgerEntry.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise IdempotencyConflict("Idempotency key was already used with different parameters")
        return existing
    if related_entry_id is not None:
        related = session.get(CreditLedgerEntry, related_entry_id)
        if related is None or related.user_id != user_id:
            raise CreditNotFound("Related ledger entry not found")
    else:
        related = None
    if entry_type == CHARGEBACK_REVERSAL:
        if related is None or related.entry_type not in {MANUAL_PURCHASE, PROMOTIONAL}:
            raise InvalidCreditOperation(
                "A chargeback reversal must reference a purchase or promotional top-up")
        prior_reversals = session.scalar(select(func.coalesce(func.sum(CreditLedgerEntry.amount), 0)).where(
            CreditLedgerEntry.user_id == user_id,
            CreditLedgerEntry.related_entry_id == related.id,
            CreditLedgerEntry.entry_type == CHARGEBACK_REVERSAL)) or 0
        if abs(int(prior_reversals)) + abs(amount) > related.amount:
            raise InvalidCreditOperation("Chargeback reversals cannot exceed the related top-up")
    entry = CreditLedgerEntry(
        user_id=user_id, amount=amount, entry_type=entry_type, status="posted",
        idempotency_key=idempotency_key, request_fingerprint=fingerprint,
        related_job_id=related_job_id, reservation_id=reservation_id,
        related_entry_id=related_entry_id, note=(note or "").strip() or None,
        metadata_json=metadata, created_by=created_by,
    )
    session.add(entry)
    session.flush()
    return entry


def post_ledger_entry(session, *, user_id: str, amount: int, entry_type: str,
                      idempotency_key: str, note: str | None = None,
                      created_by: str | None = None, related_job_id: str | None = None,
                      related_entry_id: str | None = None,
                      metadata: dict | None = None) -> CreditLedgerEntry:
    _begin_credit_write(session)
    _lock_user(session, user_id)
    return _append_locked(session, user_id=user_id, amount=amount, entry_type=entry_type,
                          idempotency_key=idempotency_key, note=note, created_by=created_by,
                          related_job_id=related_job_id, related_entry_id=related_entry_id,
                          metadata=metadata)


def credit_balance(session, user_id: str) -> CreditBalance:
    if session.get(User, user_id) is None:
        raise CreditNotFound("User not found")
    posted = session.scalar(select(func.coalesce(func.sum(CreditLedgerEntry.amount), 0)).where(
        CreditLedgerEntry.user_id == user_id,
        CreditLedgerEntry.status == "posted")) or 0
    now = utcnow()
    reserved = session.scalar(select(func.coalesce(func.sum(CreditReservation.amount_reserved), 0)).where(
        CreditReservation.user_id == user_id,
        CreditReservation.status == "active",
        or_(CreditReservation.related_job_id.is_not(None),
            CreditReservation.expires_at.is_(None), CreditReservation.expires_at > now))) or 0
    return CreditBalance(int(posted), int(reserved), int(posted) - int(reserved))


def create_reservation(session, *, user_id: str, amount: int, idempotency_key: str,
                       related_job_id: str | None = None,
                       expires_at: datetime | None = None) -> CreditReservation:
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise InvalidCreditOperation("Reservation amount must be a positive integer")
    if not idempotency_key or len(idempotency_key) > 200:
        raise InvalidCreditOperation("A bounded idempotency key is required")
    expires_at = _aware(expires_at)
    if expires_at is not None and expires_at <= utcnow():
        raise InvalidCreditOperation("Reservation expiration must be in the future")
    fingerprint = _fingerprint(amount=amount, related_job_id=related_job_id,
                               expires_at=expires_at.isoformat() if expires_at else None)
    _begin_credit_write(session)
    _lock_user(session, user_id)
    existing = session.scalar(select(CreditReservation).where(
        CreditReservation.user_id == user_id,
        CreditReservation.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise IdempotencyConflict("Idempotency key was already used with different parameters")
        return existing
    balance = credit_balance(session, user_id)
    if amount > balance.available:
        raise InsufficientCredits("Insufficient available credits")
    reservation = CreditReservation(
        user_id=user_id, amount_reserved=amount, status="active",
        idempotency_key=idempotency_key, request_fingerprint=fingerprint,
        related_job_id=related_job_id, expires_at=expires_at,
    )
    session.add(reservation)
    session.flush()
    return reservation


def _load_reservation_for_write(session, reservation_id: str) -> CreditReservation:
    _begin_credit_write(session)
    query = select(CreditReservation).where(CreditReservation.id == reservation_id)
    if session.bind.dialect.name != "sqlite":
        query = query.with_for_update()
    reservation = session.scalar(query)
    if reservation is None:
        raise CreditNotFound("Reservation not found")
    _lock_user(session, reservation.user_id)
    if (reservation.status == "active" and reservation.related_job_id is None and reservation.expires_at is not None
            and _aware(reservation.expires_at) <= utcnow()):
        reservation.status = "expired"
        session.flush()
    return reservation


def settle_reservation(session, *, reservation_id: str, actual_amount: int,
                       idempotency_key: str, created_by: str | None = None,
                       user_id: str | None = None, recovery_authorized=False):
    if isinstance(actual_amount, bool) or not isinstance(actual_amount, int) or actual_amount < 0:
        raise InvalidCreditOperation("Settlement amount must be a non-negative integer")
    if not idempotency_key or len(idempotency_key) > 200:
        raise InvalidCreditOperation("A bounded idempotency key is required")
    fingerprint = _fingerprint(reservation_id=reservation_id, actual_amount=actual_amount)
    reservation = _load_reservation_for_write(session, reservation_id)
    _guard_paid_operation(session, reservation, recovery_authorized, actual_amount)
    if user_id is not None and reservation.user_id != user_id:
        raise CreditNotFound("Reservation not found")
    if reservation.status == "settled":
        if reservation.settlement_key == idempotency_key and reservation.settlement_fingerprint == fingerprint:
            entry = session.scalar(select(CreditLedgerEntry).where(
                CreditLedgerEntry.reservation_id == reservation.id,
                CreditLedgerEntry.entry_type == USAGE))
            return reservation, entry
        raise IdempotencyConflict("Reservation was already settled differently")
    if reservation.status != "active":
        raise InvalidCreditOperation("Only an active reservation can be settled")
    if actual_amount > reservation.amount_reserved:
        raise InvalidCreditOperation("Actual usage cannot exceed the reserved amount")
    key_owner = session.scalar(select(CreditReservation).where(
        CreditReservation.user_id == reservation.user_id,
        CreditReservation.settlement_key == idempotency_key))
    if key_owner is not None and key_owner.id != reservation.id:
        raise IdempotencyConflict("Settlement key was already used for another reservation")
    entry = None
    if actual_amount:
        entry = _append_locked(
            session, user_id=reservation.user_id, amount=-actual_amount, entry_type=USAGE,
            idempotency_key="settlement:" + idempotency_key, reservation_id=reservation.id,
            related_job_id=reservation.related_job_id, created_by=created_by,
        )
    reservation.status = "settled"
    reservation.amount_settled = actual_amount
    reservation.settlement_key = idempotency_key
    reservation.settlement_fingerprint = fingerprint
    reservation.settled_at = utcnow()
    session.flush()
    return reservation, entry


def release_reservation(session, *, reservation_id: str, idempotency_key: str,
                        user_id: str | None = None, recovery_authorized=False):
    if not idempotency_key or len(idempotency_key) > 200:
        raise InvalidCreditOperation("A bounded idempotency key is required")
    fingerprint = _fingerprint(reservation_id=reservation_id)
    reservation = _load_reservation_for_write(session, reservation_id)
    _guard_paid_operation(session, reservation, recovery_authorized, None)
    if user_id is not None and reservation.user_id != user_id:
        raise CreditNotFound("Reservation not found")
    if reservation.status == "released":
        if reservation.release_key == idempotency_key and reservation.release_fingerprint == fingerprint:
            return reservation
        raise IdempotencyConflict("Reservation was already released differently")
    if reservation.status != "active":
        raise InvalidCreditOperation("Only an active reservation can be released")
    key_owner = session.scalar(select(CreditReservation).where(
        CreditReservation.user_id == reservation.user_id,
        CreditReservation.release_key == idempotency_key))
    if key_owner is not None and key_owner.id != reservation.id:
        raise IdempotencyConflict("Release key was already used for another reservation")
    reservation.status = "released"
    reservation.release_key = idempotency_key
    reservation.release_fingerprint = fingerprint
    reservation.released_at = utcnow()
    session.flush()
    return reservation


def ledger_history(session, user_id: str, *, offset=0, limit=100):
    return list(session.scalars(select(CreditLedgerEntry).where(
        CreditLedgerEntry.user_id == user_id).order_by(
            CreditLedgerEntry.created_at.desc(), CreditLedgerEntry.id.desc()).offset(offset).limit(limit)))


def reservation_history(session, user_id: str, *, offset=0, limit=100):
    return list(session.scalars(select(CreditReservation).where(
        CreditReservation.user_id == user_id).order_by(
            CreditReservation.created_at.desc(), CreditReservation.id.desc()).offset(offset).limit(limit)))


def effective_reservation_status(reservation: CreditReservation) -> str:
    if (reservation.status == "active" and reservation.related_job_id is None and reservation.expires_at is not None
            and _aware(reservation.expires_at) <= utcnow()):
        return "expired"
    return reservation.status


def _guard_paid_operation(session, reservation, authorized, amount):
    if authorized or reservation.related_job_id is None or reservation.status != 'active':
        return
    from .models import Job
    job = session.get(Job, reservation.related_job_id)
    if job and job.type in {'transcription', 'structured_text_reasoning', 'structured_visual_reasoning'}:
        raise InvalidCreditOperation('Paid job reservation requires verified recovery evidence; use AI reconciliation tooling')
