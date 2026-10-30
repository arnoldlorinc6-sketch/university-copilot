from fastapi import APIRouter, Depends, File, Form, Request, UploadFile

from ..auth import current_identity
from ..schemas import JobInfo
from ..transcriptions import execute_transcription

router = APIRouter()


@router.post("/transcriptions", response_model=JobInfo, status_code=201)
def create_transcription(request: Request,
                         file: UploadFile = File(...),
                         idempotency_key: str = Form(...),
                         language: str | None = Form(default=None),
                         prompt: str | None = Form(default=None),
                         identity=Depends(current_identity)):
    user, _device = identity
    return execute_transcription(app=request.app, user_id=user.id, upload=file,
                                 idempotency_key=idempotency_key,
                                 language=language, prompt=prompt)
