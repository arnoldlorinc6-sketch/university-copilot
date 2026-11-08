from __future__ import annotations

from fastapi import FastAPI

from .config import BackendSettings
from .db import prepare_schema, make_engine, make_session_factory
from .routes import activation, credits, health, jobs, me, transcriptions, reasoning
from fastapi.exceptions import RequestValidationError
from .reasoning_http import ReasoningBodyLimitMiddleware, safe_validation_error


def create_app(settings: BackendSettings | None = None, *, engine=None) -> FastAPI:
    settings = settings or BackendSettings.from_env()
    settings.validate()
    from .deployment import prepare_temp_directory
    prepare_temp_directory(settings)
    engine = engine or make_engine(settings.database_url)
    prepare_schema(engine, settings)
    app = FastAPI(title="University Copilot Backend", version=settings.service_version,
                  redirect_slashes=settings.environment != 'production')
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    from .job_recovery import reconcile_jobs
    app.state.recovery_summary = reconcile_jobs(app.state.session_factory)
    app.add_middleware(ReasoningBodyLimitMiddleware)
    from .hosted_http import HostedBodyLimitMiddleware
    app.add_middleware(HostedBodyLimitMiddleware)
    app.add_exception_handler(RequestValidationError, safe_validation_error)
    if settings.environment == 'production':
        from starlette.responses import JSONResponse
        async def safe_internal_error(request, exception):
            return JSONResponse({'detail': 'Backend request failed.'}, status_code=500)
        app.add_exception_handler(Exception, safe_internal_error)
    for router in (health.router, activation.router, me.router, jobs.router, credits.router,
                   transcriptions.router, reasoning.router):
        app.include_router(router)
    return app
