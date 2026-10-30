from fastapi import APIRouter, Depends, Request

from ai_contracts.reasoning import ReasoningRequest
from ..auth import current_identity
from ..reasoning import execute_reasoning
from ..schemas import JobInfo

router = APIRouter()


@router.post('/reasoning/text', response_model=JobInfo, status_code=201)
def text_reasoning(body: ReasoningRequest, request: Request, identity=Depends(current_identity)):
    user, _ = identity
    return execute_reasoning(app=request.app, user_id=user.id, body=body, visual=False)


@router.post('/reasoning/visual', response_model=JobInfo, status_code=201)
def visual_reasoning(body: ReasoningRequest, request: Request, identity=Depends(current_identity)):
    user, _ = identity
    return execute_reasoning(app=request.app, user_id=user.id, body=body, visual=True)
