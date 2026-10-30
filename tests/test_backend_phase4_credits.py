from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.app.config import BackendSettings
from backend.app.credits import (ADMIN_ADJUSTMENT, CHARGEBACK_REVERSAL,
                                 MANUAL_PURCHASE, PROMOTIONAL, REFUND, USAGE,
                                 IdempotencyConflict, InsufficientCredits,
                                 InvalidCreditOperation, create_reservation,
                                 credit_balance, ledger_history,
                                 post_ledger_entry, release_reservation,
                                 settle_reservation)
from backend.app.db import initialize_schema, make_engine, make_session_factory
from backend.app.main import create_app
from backend.app.models import CreditLedgerEntry, CreditReservation, DeviceSession, utcnow
from backend.app.services import create_invite, create_user, disable_user, revoke_device


@pytest.fixture()
def environment():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    app = create_app(BackendSettings(database_url="sqlite://"), engine=engine)
    return app, sessions


def new_user(sessions, name="Credit Pilot"):
    with sessions.begin() as session:
        return create_user(session, name).id


def post(sessions, user_id, amount, entry_type, key, note=None, related_entry_id=None):
    with sessions.begin() as session:
        return post_ledger_entry(session, user_id=user_id, amount=amount,
                                 entry_type=entry_type, idempotency_key=key,
                                 note=note, related_entry_id=related_entry_id,
                                 created_by="test-admin").id


def balance(sessions, user_id):
    with sessions() as session:
        return credit_balance(session, user_id)


def activate(sessions, app, user_id):
    with sessions.begin() as session:
        _invite, code = create_invite(session, user_id)
    response = TestClient(app).post("/activate-device", json={"invite_code": code})
    return response.json()["device_token"]


def auth(token):
    return {"Authorization": "Bearer " + token}


def test_new_user_zero_and_all_entry_types_affect_posted_balance(environment):
    _app, sessions = environment
    user = new_user(sessions)
    assert balance(sessions, user).posted == 0
    purchase = post(sessions, user, 200, MANUAL_PURCHASE, "purchase-1")
    post(sessions, user, 100, PROMOTIONAL, "promo-1")
    post(sessions, user, -25, USAGE, "usage-1")
    post(sessions, user, 10, REFUND, "refund-1", "Usage correction", purchase)
    post(sessions, user, 5, ADMIN_ADJUSTMENT, "adjust-plus", "Admin correction")
    post(sessions, user, -3, ADMIN_ADJUSTMENT, "adjust-minus", "Admin correction")
    post(sessions, user, -40, CHARGEBACK_REVERSAL, "chargeback-1",
         "Verified chargeback", purchase)
    value = balance(sessions, user)
    assert value.posted == 247
    assert value.reserved == 0 and value.available == 247


def test_ledger_entries_are_immutable(environment):
    _app, sessions = environment
    user = new_user(sessions)
    entry_id = post(sessions, user, 100, PROMOTIONAL, "immutable")
    with pytest.raises(ValueError, match="immutable"):
        with sessions.begin() as session:
            session.get(CreditLedgerEntry, entry_id).note = "changed"
    with pytest.raises(ValueError, match="immutable"):
        with sessions.begin() as session:
            session.delete(session.get(CreditLedgerEntry, entry_id))
    assert balance(sessions, user).posted == 100


def test_ledger_idempotency_and_conflicting_reuse(environment):
    _app, sessions = environment
    user = new_user(sessions)
    first = post(sessions, user, 200, MANUAL_PURCHASE, "PILOT-1")
    assert post(sessions, user, 200, MANUAL_PURCHASE, "PILOT-1") == first
    assert balance(sessions, user).posted == 200
    with pytest.raises(IdempotencyConflict):
        post(sessions, user, 201, MANUAL_PURCHASE, "PILOT-1")
    refund = post(sessions, user, 20, REFUND, "refund", "Correction", first)
    assert post(sessions, user, 20, REFUND, "refund", "Correction", first) == refund
    assert balance(sessions, user).posted == 220


def test_chargeback_must_reference_and_not_exceed_top_up(environment):
    _app, sessions = environment
    user = new_user(sessions)
    purchase = post(sessions, user, 100, MANUAL_PURCHASE, "purchase")
    with pytest.raises(InvalidCreditOperation):
        post(sessions, user, -10, CHARGEBACK_REVERSAL, "missing-link", "Chargeback")
    post(sessions, user, -60, CHARGEBACK_REVERSAL, "partial", "Chargeback", purchase)
    with pytest.raises(InvalidCreditOperation):
        post(sessions, user, -41, CHARGEBACK_REVERSAL, "too-large", "Chargeback", purchase)
    assert balance(sessions, user).posted == 40


def test_reservations_change_available_not_posted_and_accumulate(environment):
    _app, sessions = environment
    user = new_user(sessions)
    post(sessions, user, 1000, PROMOTIONAL, "seed")
    with sessions.begin() as session:
        first = create_reservation(session, user_id=user, amount=200,
                                   idempotency_key="reserve-1")
    with sessions.begin() as session:
        duplicate = create_reservation(session, user_id=user, amount=200,
                                       idempotency_key="reserve-1")
    assert duplicate.id == first.id
    with sessions.begin() as session:
        create_reservation(session, user_id=user, amount=100, idempotency_key="reserve-2")
    value = balance(sessions, user)
    assert (value.posted, value.reserved, value.available) == (1000, 300, 700)
    with sessions.begin() as session:
        with pytest.raises(InsufficientCredits):
            create_reservation(session, user_id=user, amount=701, idempotency_key="too-much")
    with sessions.begin() as session:
        with pytest.raises(IdempotencyConflict):
            create_reservation(session, user_id=user, amount=201,
                               idempotency_key="reserve-1")


def test_settlement_below_reservation_is_atomic_and_idempotent(environment):
    _app, sessions = environment
    user = new_user(sessions)
    post(sessions, user, 1000, PROMOTIONAL, "seed")
    with sessions.begin() as session:
        reservation = create_reservation(session, user_id=user, amount=200,
                                         idempotency_key="job:1:reserve")
        reservation_id = reservation.id
    with sessions.begin() as session:
        settled, usage = settle_reservation(session, reservation_id=reservation_id,
                                            actual_amount=137,
                                            idempotency_key="job:1:settle")
        usage_id = usage.id
    assert settled.status == "settled" and usage.amount == -137
    assert (balance(sessions, user).posted, balance(sessions, user).available) == (863, 863)
    with sessions.begin() as session:
        again, same_usage = settle_reservation(session, reservation_id=reservation_id,
                                               actual_amount=137,
                                               idempotency_key="job:1:settle")
    assert again.id == reservation_id and same_usage.id == usage_id
    assert balance(sessions, user).posted == 863
    with sessions.begin() as session:
        with pytest.raises(InvalidCreditOperation):
            release_reservation(session, reservation_id=reservation_id,
                                idempotency_key="release-settled")


def test_release_restores_availability_and_cannot_settle(environment):
    _app, sessions = environment
    user = new_user(sessions)
    post(sessions, user, 300, PROMOTIONAL, "seed")
    with sessions.begin() as session:
        reservation = create_reservation(session, user_id=user, amount=120,
                                         idempotency_key="reserve")
        reservation_id = reservation.id
    assert balance(sessions, user).available == 180
    with sessions.begin() as session:
        released = release_reservation(session, reservation_id=reservation_id,
                                       idempotency_key="release")
    assert released.status == "released" and balance(sessions, user).available == 300
    with sessions.begin() as session:
        assert release_reservation(session, reservation_id=reservation_id,
                                   idempotency_key="release").id == reservation_id
    with sessions.begin() as session:
        with pytest.raises(InvalidCreditOperation):
            settle_reservation(session, reservation_id=reservation_id, actual_amount=10,
                               idempotency_key="settle-released")


def test_reservation_ownership_is_enforced_by_service(environment):
    _app, sessions = environment
    owner = new_user(sessions, "Owner")
    other = new_user(sessions, "Other")
    post(sessions, owner, 100, PROMOTIONAL, "seed")
    with sessions.begin() as session:
        reservation = create_reservation(session, user_id=owner, amount=50,
                                         idempotency_key="reserve")
        reservation_id = reservation.id
    from backend.app.credits import CreditNotFound
    with sessions.begin() as session:
        with pytest.raises(CreditNotFound):
            settle_reservation(session, reservation_id=reservation_id, actual_amount=10,
                               idempotency_key="other-settle", user_id=other)


def test_rollback_leaves_ledger_and_reservations_consistent(environment):
    _app, sessions = environment
    user = new_user(sessions)
    with pytest.raises(RuntimeError):
        with sessions.begin() as session:
            post_ledger_entry(session, user_id=user, amount=100, entry_type=PROMOTIONAL,
                              idempotency_key="rolled-back")
            raise RuntimeError("rollback")
    assert balance(sessions, user).posted == 0


def test_concurrent_sqlite_reservations_cannot_overspend(tmp_path):
    database = tmp_path / "credits.db"
    engine = make_engine("sqlite:///" + database.as_posix())
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    user = new_user(sessions)
    post(sessions, user, 100, PROMOTIONAL, "seed")

    def reserve(key):
        try:
            with sessions.begin() as session:
                create_reservation(session, user_id=user, amount=80, idempotency_key=key)
            return "created"
        except InsufficientCredits:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, ("concurrent-1", "concurrent-2")))
    assert sorted(results) == ["created", "rejected"]
    assert balance(sessions, user).available == 20


def test_user_credit_endpoints_are_authenticated_scoped_and_read_only(environment):
    app, sessions = environment
    user1 = new_user(sessions, "One")
    user2 = new_user(sessions, "Two")
    post(sessions, user1, 500, PROMOTIONAL, "one-seed")
    post(sessions, user2, 900, PROMOTIONAL, "two-seed")
    token1 = activate(sessions, app, user1)
    client = TestClient(app)
    assert client.get("/credits/balance").status_code == 401
    assert client.get("/credits/balance", headers=auth(token1)).json() == {
        "posted": 500, "reserved": 0, "available": 500,
    }
    ledger = client.get("/credits/ledger", headers=auth(token1)).json()
    assert [item["amount"] for item in ledger["items"]] == [500]
    assert client.post("/credits/ledger", headers=auth(token1), json={"amount": 999}).status_code == 405
    assert client.post("/credits/balance", headers=auth(token1), json={"posted": 999}).status_code == 405


def test_revoked_and_disabled_devices_cannot_read_credits(environment):
    app, sessions = environment
    user = new_user(sessions)
    token = activate(sessions, app, user)
    with sessions.begin() as session:
        device = session.scalar(select(DeviceSession).where(DeviceSession.user_id == user))
        revoke_device(session, device.id)
    assert TestClient(app).get("/credits/balance", headers=auth(token)).status_code == 401
    user2 = new_user(sessions, "Disabled")
    token2 = activate(sessions, app, user2)
    with sessions.begin() as session:
        disable_user(session, user2)
    assert TestClient(app).get("/credits/balance", headers=auth(token2)).status_code == 401


def test_connection_test_job_remains_zero_cost(environment):
    app, sessions = environment
    user = new_user(sessions)
    post(sessions, user, 100, PROMOTIONAL, "seed")
    token = activate(sessions, app, user)
    response = TestClient(app).post("/jobs", headers=auth(token),
                                    json={"type": "connection_test"})
    assert response.status_code == 201
    assert balance(sessions, user).posted == 100
    with sessions() as session:
        assert len(ledger_history(session, user)) == 1
