from fastapi import APIRouter, Depends, Query

from ..auth import current_identity, database_session
from ..credits import (credit_balance, effective_reservation_status,
                       ledger_history, reservation_history)
from ..schemas import (CreditBalanceInfo, CreditLedgerInfo, CreditLedgerPage,
                       CreditReservationInfo, CreditReservationPage)

router = APIRouter(prefix="/credits", tags=["credits"])


@router.get("/balance", response_model=CreditBalanceInfo)
def balance(identity=Depends(current_identity), session=Depends(database_session)):
    user, _device = identity
    value = credit_balance(session, user.id)
    return CreditBalanceInfo(posted=value.posted, reserved=value.reserved,
                             available=value.available)


@router.get("/ledger", response_model=CreditLedgerPage)
def ledger(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200),
           identity=Depends(current_identity), session=Depends(database_session)):
    user, _device = identity
    items = ledger_history(session, user.id, offset=offset, limit=limit)
    return CreditLedgerPage(items=[CreditLedgerInfo.model_validate(item) for item in items],
                            offset=offset, limit=limit)


@router.get("/reservations", response_model=CreditReservationPage)
def reservations(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200),
                 identity=Depends(current_identity), session=Depends(database_session)):
    user, _device = identity
    items = reservation_history(session, user.id, offset=offset, limit=limit)
    results = []
    for item in items:
        value = CreditReservationInfo.model_validate(item)
        value.status = effective_reservation_status(item)
        results.append(value)
    return CreditReservationPage(
        items=results,
        offset=offset, limit=limit,
    )
