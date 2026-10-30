"""Fully local Phase 4 credit ledger and reservation check."""
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.app.credits import (MANUAL_PURCHASE, PROMOTIONAL, REFUND,
                                 IdempotencyConflict, create_reservation,
                                 credit_balance, ledger_history,
                                 post_ledger_entry, settle_reservation)
from backend.app.db import initialize_schema, make_session_factory
from backend.app.models import CreditLedgerEntry
from backend.app.services import create_user


def main():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    with sessions.begin() as session:
        user_id = create_user(session, "Phase 4 local check").id
    with sessions.begin() as session:
        promo = post_ledger_entry(session, user_id=user_id, amount=1000,
                                  entry_type=PROMOTIONAL, idempotency_key="check:promo")
    with sessions.begin() as session:
        purchase = post_ledger_entry(session, user_id=user_id, amount=2000,
                                     entry_type=MANUAL_PURCHASE,
                                     idempotency_key="check:purchase")
    with sessions.begin() as session:
        duplicate = post_ledger_entry(session, user_id=user_id, amount=2000,
                                      entry_type=MANUAL_PURCHASE,
                                      idempotency_key="check:purchase")
        assert duplicate.id == purchase.id
    with sessions.begin() as session:
        try:
            post_ledger_entry(session, user_id=user_id, amount=2001,
                              entry_type=MANUAL_PURCHASE,
                              idempotency_key="check:purchase")
        except IdempotencyConflict:
            pass
        else:
            raise AssertionError("Conflicting idempotency reuse was accepted")
    with sessions.begin() as session:
        reservation = create_reservation(session, user_id=user_id, amount=200,
                                         idempotency_key="check:reserve")
        reservation_id = reservation.id
    with sessions() as session:
        assert credit_balance(session, user_id).available == 2800
    with sessions.begin() as session:
        settled, usage = settle_reservation(session, reservation_id=reservation_id,
                                            actual_amount=137,
                                            idempotency_key="check:settle")
        assert settled.status == "settled" and usage.amount == -137
    with sessions.begin() as session:
        again, same_usage = settle_reservation(session, reservation_id=reservation_id,
                                               actual_amount=137,
                                               idempotency_key="check:settle")
        assert again.id == reservation_id and same_usage.id == usage.id
    with sessions.begin() as session:
        post_ledger_entry(session, user_id=user_id, amount=37, entry_type=REFUND,
                          idempotency_key="check:refund", note="Local check correction",
                          related_entry_id=usage.id)
    with sessions() as session:
        value = credit_balance(session, user_id)
        assert (value.posted, value.reserved, value.available) == (2900, 0, 2900)
        assert len(ledger_history(session, user_id)) == 4
    print("Phase 4 credit ledger check passed.")


if __name__ == "__main__":
    main()

