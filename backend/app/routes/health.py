from fastapi import APIRouter, Request

from ..schemas import HealthResponse
from ..reasoning import capabilities
from ..db import prepare_schema
from starlette.responses import JSONResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health(request: Request):
    settings = request.app.state.settings
    return HealthResponse(version=settings.service_version,
                          capabilities=capabilities(settings),
                          transcription_available=settings.transcription_available)


@router.get('/ready')
def ready(request: Request):
    # No identities, provider probes, schema DDL or recovery DML on health checks.
    try:
        from sqlalchemy import text
        with request.app.state.engine.connect() as connection:
            connection.execute(text('SELECT 1'))
        if request.app.state.settings.environment == 'production':
            prepare_schema(request.app.state.engine, request.app.state.settings)
    except Exception:
        return JSONResponse({'status': 'not_ready'}, status_code=503)
    return {'status': 'ready', 'deployment': request.app.state.settings.deployment_label}
