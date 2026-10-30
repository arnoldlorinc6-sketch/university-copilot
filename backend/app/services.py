from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from .models import DeviceSession, Invite, Job, User, utcnow
from .security import hash_matches, new_opaque_secret, secret_hash


class ServiceError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def create_user(session, display_name=None, email=None, role="user") -> User:
    if role not in {"user", "admin"}:
        raise ValueError("role must be user or admin")
    user = User(display_name=display_name or None, email=email or None, role=role)
    session.add(user)
    session.flush()
    return user


def create_invite(session, user_id: str, *, hours=24, created_by=None) -> tuple[Invite, str]:
    user = session.get(User, user_id)
    if user is None:
        raise ServiceError("user_not_found")
    raw = new_opaque_secret()
    invite = Invite(user_id=user.id, code_hash=secret_hash(raw),
                    expires_at=utcnow() + timedelta(hours=hours), created_by=created_by)
    session.add(invite)
    session.flush()
    return invite, raw


def activate_device(session, invite_code: str, device_label: str | None, token_days=365):
    now = utcnow()
    invite = session.scalar(select(Invite).where(Invite.code_hash == secret_hash(invite_code)))
    if (invite is None or not hash_matches(invite_code, invite.code_hash)
            or invite.revoked_at is not None or invite.activated_at is not None
            or as_utc(invite.expires_at) <= now):
        raise ServiceError("invalid_invite")
    user = session.get(User, invite.user_id)
    if user is None or user.status != "active":
        raise ServiceError("invalid_invite")
    consume_statement = update(Invite).where(
        Invite.id == invite.id,
        Invite.activated_at.is_(None),
        Invite.revoked_at.is_(None),
        Invite.expires_at > now,
    ).values(activated_at=now).execution_options(synchronize_session=False)
    consumed = session.execute(consume_statement)
    if consumed.rowcount != 1:
        raise ServiceError("invalid_invite")
    raw_token = new_opaque_secret()
    expires = now + timedelta(days=token_days) if token_days is not None else None
    device = DeviceSession(user_id=user.id, token_hash=secret_hash(raw_token),
                           device_label=device_label or None, expires_at=expires)
    session.add(device)
    session.flush()
    return device, raw_token, user


def authenticate_device(session, token: str):
    if not token:
        raise ServiceError("invalid_token")
    device = session.scalar(select(DeviceSession).where(
        DeviceSession.token_hash == secret_hash(token)))
    now = utcnow()
    if (device is None or not hash_matches(token, device.token_hash) or device.revoked_at is not None
            or (device.expires_at is not None and as_utc(device.expires_at) <= now)):
        raise ServiceError("invalid_token")
    user = session.get(User, device.user_id)
    if user is None or user.status != "active":
        raise ServiceError("invalid_token")
    device.last_seen_at = now
    return user, device


def create_connection_job(session, user: User) -> Job:
    job = Job(user_id=user.id, type="connection_test", status="completed",
              result_json={"message": "Backend connection successful"})
    session.add(job)
    session.flush()
    return job


def revoke_device(session, device_id: str) -> bool:
    device = session.get(DeviceSession, device_id)
    if device is None:
        return False
    device.revoked_at = utcnow()
    return True


def revoke_invite(session, invite_id: str) -> bool:
    invite = session.get(Invite, invite_id)
    if invite is None or invite.activated_at is not None:
        return False
    invite.revoked_at = utcnow()
    return True


def disable_user(session, user_id: str) -> bool:
    user = session.get(User, user_id)
    if user is None:
        return False
    user.status = "disabled"
    user.updated_at = utcnow()
    return True
