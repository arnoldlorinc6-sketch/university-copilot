"""Minimal local/pilot administration CLI.

Invite values are printed once by the explicit create-invite command and are
never persisted in plaintext or written to application logs.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
from pathlib import Path
import sys
import json
from dataclasses import replace

from sqlalchemy import select

from .app.config import BackendSettings
from .app.db import prepare_schema, make_engine, make_session_factory, transaction
from .app.models import DeviceSession, Invite, User
from .app.credits import (ADMIN_ADJUSTMENT, CHARGEBACK_REVERSAL,
                          MANUAL_PURCHASE, PROMOTIONAL, REFUND, CreditError,
                          create_reservation, credit_balance, ledger_history,
                          effective_reservation_status,
                          post_ledger_entry, release_reservation,
                          reservation_history, settle_reservation)
from .app.models import utcnow
from .app.services import (create_invite, create_user, disable_user,
                           revoke_device, revoke_invite)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="University Copilot pilot administration")
    result.add_argument("--database-url", help="Override UNIVERSITY_COPILOT_DATABASE_URL")
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser('purge-reasoning-results')
    inspect_ai = commands.add_parser('inspect-ai-jobs')
    inspect_ai.add_argument('--limit', type=int, default=100)
    reconcile_ai = commands.add_parser('reconcile-ai-jobs')
    reconcile_ai.add_argument('--limit', type=int, default=100)
    resolve = commands.add_parser('resolve-ai-job')
    resolve.add_argument('--job', required=True)
    resolve.add_argument('--decision', choices=('settle', 'release', 'waive_uncertain'), required=True)
    resolve.add_argument('--credits', type=int, required=True)
    resolve.add_argument('--reference', required=True)
    resolve.add_argument('--reason', required=True)
    resolve.add_argument('--evidence-reference', required=True)
    resolve.add_argument('--evidence-kind', choices=('provider_metered_usage', 'provider_nonbillable_confirmation', 'operator_risk_acceptance'), required=True)
    resolve.add_argument('--usage-basis', required=True)
    resolve.add_argument('--usage-file', help='Small JSON file with metered usage; required for settlement')
    resolve.add_argument('--actor', required=True)
    resolve.add_argument('--confirm-execution-stopped', action='store_true')
    resolve.add_argument('--cap-to-reservation', action='store_true', help='Explicitly waive evidenced service credits exceeding the hold; never debit more than reserved')
    resolve.add_argument('--accept-unknown-provider-cost', action='store_true', help='Operator accepts unknown provider expense for an unrecoverable outcome; records no invented usage/cost')
    audit = commands.add_parser('inspect-ai-resolutions')
    audit.add_argument('--limit', type=int, default=100)
    create = commands.add_parser("create-user")
    create.add_argument("--name")
    create.add_argument("--email")
    create.add_argument("--role", choices=("user", "admin"), default="user")
    invite = commands.add_parser("create-invite")
    invite.add_argument("--user", required=True)
    invite.add_argument("--hours", type=int, default=24)
    commands.add_parser("list-users")
    invites = commands.add_parser("list-invites")
    invites.add_argument("--user")
    revoke_invite_command = commands.add_parser("revoke-invite")
    revoke_invite_command.add_argument("--invite", required=True)
    devices = commands.add_parser("list-devices")
    devices.add_argument("--user")
    revoke = commands.add_parser("revoke-device")
    revoke.add_argument("--device", required=True)
    disable = commands.add_parser("disable-user")
    disable.add_argument("--user", required=True)
    reset = commands.add_parser("reset-dev-db")
    reset.add_argument("--yes", action="store_true")
    add = commands.add_parser("add-credits")
    add.add_argument("--user", required=True)
    add.add_argument("--amount", type=int, required=True)
    add.add_argument("--type", choices=("promotional", "manual_purchase"), required=True)
    add.add_argument("--reference", required=True)
    add.add_argument("--note")
    adjust = commands.add_parser("adjust-credits")
    adjust.add_argument("--user", required=True)
    adjust.add_argument("--amount", type=int, required=True)
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--reference", required=True)
    refund = commands.add_parser("refund-credits")
    refund.add_argument("--user", required=True)
    refund.add_argument("--amount", type=int, required=True)
    refund.add_argument("--reason", required=True)
    refund.add_argument("--reference", required=True)
    refund.add_argument("--related-entry")
    chargeback = commands.add_parser("chargeback-credits")
    chargeback.add_argument("--user", required=True)
    chargeback.add_argument("--amount", type=int, required=True)
    chargeback.add_argument("--reason", required=True)
    chargeback.add_argument("--reference", required=True)
    chargeback.add_argument("--related-entry", required=True)
    balance = commands.add_parser("credit-balance")
    balance.add_argument("--user", required=True)
    history = commands.add_parser("credit-history")
    history.add_argument("--user", required=True)
    history.add_argument("--limit", type=int, default=100)
    reserve = commands.add_parser("reserve-credits")
    reserve.add_argument("--user", required=True)
    reserve.add_argument("--amount", type=int, required=True)
    reserve.add_argument("--reference", required=True)
    reserve.add_argument("--job")
    reserve.add_argument("--expires-minutes", type=int)
    settle = commands.add_parser("settle-reservation")
    settle.add_argument("--reservation", required=True)
    settle.add_argument("--amount", type=int, required=True)
    settle.add_argument("--reference", required=True)
    release = commands.add_parser("release-reservation")
    release.add_argument("--reservation", required=True)
    release.add_argument("--reference", required=True)
    reservations = commands.add_parser("credit-reservations")
    reservations.add_argument("--user", required=True)
    reservations.add_argument("--limit", type=int, default=100)
    return result


def _sqlite_path(database_url: str) -> Path:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix) or database_url == "sqlite:///:memory:":
        raise SystemExit("reset-dev-db is allowed only for a file-backed SQLite development database")
    return Path(database_url[len(prefix):]).resolve()


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    settings = BackendSettings.from_env()
    database_url = args.database_url or settings.database_url
    settings = replace(settings, database_url=database_url)
    settings.validate()
    if args.command == "reset-dev-db":
        if settings.environment != 'development':
            raise SystemExit('reset-dev-db is forbidden in production')
        if not args.yes:
            raise SystemExit("Refusing to reset without --yes")
        path = _sqlite_path(database_url)
        if path.exists():
            path.unlink()
        print(f"Reset development database: {path}")
        return 0
    engine = make_engine(database_url)
    prepare_schema(engine, settings)
    sessions = make_session_factory(engine)
    with transaction(sessions) as session:
        if args.command == 'inspect-ai-jobs':
            from .app.job_recovery import inspect_recovery
            print(json.dumps(inspect_recovery(session, limit=args.limit)))
        elif args.command == 'reconcile-ai-jobs':
            from .app.job_recovery import reconcile_jobs
            print(json.dumps(reconcile_jobs(sessions, limit=args.limit)))
        elif args.command == 'resolve-ai-job':
            from .app.job_recovery import resolve_job
            usage = None
            if args.usage_file:
                try:
                    with open(args.usage_file, 'rb') as stream:
                        data = stream.read(8193)
                    if len(data) > 8192:
                        raise ValueError()
                    usage = json.loads(data)
                except Exception:
                    raise SystemExit('Invalid bounded metering evidence file') from None
            decision = resolve_job(session, job_id=args.job, decision=args.decision, amount=args.credits,
                reference=args.reference, reason=args.reason, evidence_reference=args.evidence_reference,
                evidence_kind=args.evidence_kind, usage_basis=args.usage_basis, usage=usage,
                actor=args.actor, execution_stopped=args.confirm_execution_stopped,
                cap_to_reservation=args.cap_to_reservation, accept_unknown_cost=args.accept_unknown_provider_cost)
            print(json.dumps({'job_id': decision.job_id, 'decision': decision.decision,
                              'charged_credits': decision.charged_credits,
                              'calculated_credits': decision.calculated_credits, 'waived_credits': decision.waived_credits}))
        elif args.command == 'inspect-ai-resolutions':
            from .app.models import AIJobResolution
            if not 1 <= args.limit <= 1000:
                raise SystemExit('Limit must be 1..1000')
            decisions = session.scalars(select(AIJobResolution).order_by(AIJobResolution.created_at).limit(args.limit))
            print(json.dumps([{'job_id': d.job_id, 'decision': d.decision, 'charged_credits': d.charged_credits,
                               'calculated_credits': d.calculated_credits, 'waived_credits': d.waived_credits,
                               'created_at': d.created_at.isoformat()} for d in decisions]))
        elif args.command == 'purge-reasoning-results':
            from .app.reasoning import purge_expired_results
            print(f'Expired reasoning results removed: {purge_expired_results(session)}')
        elif args.command == "create-user":
            user = create_user(session, args.name, args.email, args.role)
            print(user.id)
        elif args.command == "create-invite":
            if args.hours <= 0:
                raise SystemExit("--hours must be positive")
            _invite, raw = create_invite(session, args.user, hours=args.hours, created_by="admin-cli")
            print("Invite code (shown once):")
            print(raw)
        elif args.command == "list-users":
            for user in session.scalars(select(User).order_by(User.created_at)):
                print(f"{user.id}\t{user.role}\t{user.status}\t{user.display_name or ''}\t{user.email or ''}")
        elif args.command == "list-invites":
            query = select(Invite).order_by(Invite.created_at)
            if args.user:
                query = query.where(Invite.user_id == args.user)
            for invite in session.scalars(query):
                state = "used" if invite.activated_at else "revoked" if invite.revoked_at else "available"
                print(f"{invite.id}\t{invite.user_id}\t{state}\t{invite.expires_at.isoformat()}")
        elif args.command == "revoke-invite":
            if not revoke_invite(session, args.invite):
                raise SystemExit("Invite not found or already used")
            print("Invite revoked")
        elif args.command == "list-devices":
            query = select(DeviceSession).order_by(DeviceSession.created_at)
            if args.user:
                query = query.where(DeviceSession.user_id == args.user)
            for device in session.scalars(query):
                state = "revoked" if device.revoked_at else "active"
                print(f"{device.id}\t{device.user_id}\t{state}\t{device.device_label or ''}")
        elif args.command == "revoke-device":
            if not revoke_device(session, args.device):
                raise SystemExit("Device not found")
            print("Device revoked")
        elif args.command == "disable-user":
            if not disable_user(session, args.user):
                raise SystemExit("User not found")
            print("User disabled")
        elif args.command == "add-credits":
            if args.amount <= 0:
                raise SystemExit("--amount must be positive")
            entry_type = PROMOTIONAL if args.type == "promotional" else MANUAL_PURCHASE
            entry = post_ledger_entry(session, user_id=args.user, amount=args.amount,
                                      entry_type=entry_type, idempotency_key=args.reference,
                                      note=args.note, created_by="admin-cli")
            print(f"{entry.id}\t{entry.entry_type}\t{entry.amount}")
        elif args.command == "adjust-credits":
            entry = post_ledger_entry(session, user_id=args.user, amount=args.amount,
                                      entry_type=ADMIN_ADJUSTMENT,
                                      idempotency_key=args.reference, note=args.reason,
                                      created_by="admin-cli")
            print(f"{entry.id}\t{entry.entry_type}\t{entry.amount}")
        elif args.command == "refund-credits":
            if args.amount <= 0:
                raise SystemExit("--amount must be positive")
            entry = post_ledger_entry(session, user_id=args.user, amount=args.amount,
                                      entry_type=REFUND, idempotency_key=args.reference,
                                      note=args.reason, related_entry_id=args.related_entry,
                                      created_by="admin-cli")
            print(f"{entry.id}\t{entry.entry_type}\t{entry.amount}")
        elif args.command == "chargeback-credits":
            if args.amount <= 0:
                raise SystemExit("--amount must be positive")
            entry = post_ledger_entry(session, user_id=args.user, amount=-args.amount,
                                      entry_type=CHARGEBACK_REVERSAL,
                                      idempotency_key=args.reference, note=args.reason,
                                      related_entry_id=args.related_entry,
                                      created_by="admin-cli")
            print(f"{entry.id}\t{entry.entry_type}\t{entry.amount}")
        elif args.command == "credit-balance":
            value = credit_balance(session, args.user)
            print(f"posted={value.posted}\treserved={value.reserved}\tavailable={value.available}")
        elif args.command == "credit-history":
            if not 1 <= args.limit <= 1000:
                raise SystemExit("--limit must be between 1 and 1000")
            for entry in ledger_history(session, args.user, limit=args.limit):
                print(f"{entry.id}\t{entry.created_at.isoformat()}\t{entry.entry_type}\t{entry.amount}\t{entry.idempotency_key}\t{entry.note or ''}")
        elif args.command == "reserve-credits":
            expires = None
            if args.expires_minutes is not None:
                if args.expires_minutes <= 0:
                    raise SystemExit("--expires-minutes must be positive")
                expires = utcnow() + timedelta(minutes=args.expires_minutes)
            reservation = create_reservation(session, user_id=args.user, amount=args.amount,
                                             idempotency_key=args.reference,
                                             related_job_id=args.job, expires_at=expires)
            print(f"{reservation.id}\t{reservation.status}\t{reservation.amount_reserved}")
        elif args.command == "settle-reservation":
            reservation, entry = settle_reservation(
                session, reservation_id=args.reservation, actual_amount=args.amount,
                idempotency_key=args.reference, created_by="admin-cli")
            print(f"{reservation.id}\t{reservation.status}\t{reservation.amount_settled}\t{entry.id if entry else ''}")
        elif args.command == "release-reservation":
            reservation = release_reservation(session, reservation_id=args.reservation,
                                              idempotency_key=args.reference)
            print(f"{reservation.id}\t{reservation.status}")
        elif args.command == "credit-reservations":
            if not 1 <= args.limit <= 1000:
                raise SystemExit("--limit must be between 1 and 1000")
            for reservation in reservation_history(session, args.user, limit=args.limit):
                print(f"{reservation.id}\t{effective_reservation_status(reservation)}\t{reservation.amount_reserved}\t{reservation.amount_settled if reservation.amount_settled is not None else ''}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CreditError as error:
        raise SystemExit(str(error)) from None
