from fastapi import APIRouter, Request

from ..schemas import HealthResponse
from ..reasoning import capabilities

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health(request: Request):
    settings = request.app.state.settings
    return HealthResponse(version=settings.service_version,
                          capabilities=capabilities(settings),
                          transcription_available=settings.transcription_available)
