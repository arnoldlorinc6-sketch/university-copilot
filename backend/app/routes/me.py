from fastapi import APIRouter, Depends

from ..auth import current_identity
from ..schemas import UserInfo

router = APIRouter()


@router.get("/me", response_model=UserInfo)
def me(identity=Depends(current_identity)):
    user, _device = identity
    return UserInfo.model_validate(user)

