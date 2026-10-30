from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import database_session
from ..schemas import ActivationRequest, ActivationResponse, UserInfo
from ..services import ServiceError, activate_device

router = APIRouter()


@router.post("/activate-device", response_model=ActivationResponse, status_code=201)
def activate(body: ActivationRequest, request: Request, session=Depends(database_session)):
    try:
        _device, token, user = activate_device(
            session, body.invite_code, body.device_label,
            request.app.state.settings.device_token_days,
        )
    except ServiceError:
        raise HTTPException(status_code=400, detail="Invite is invalid, expired, or already used") from None
    return ActivationResponse(device_token=token, user=UserInfo.model_validate(user))

