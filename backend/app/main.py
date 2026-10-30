from __future__ import annotations

from fastapi import FastAPI

from .config import BackendSettings
from .db import initialize_schema, make_engine, make_session_factory
from .routes import activation, credits, health, jobs, me, transcriptions, reasoning
from fastapi.exceptions import RequestValidationError
from .reasoning_http import ReasoningBodyLimitMiddleware, safe_validation_error


def create_app(settings: BackendSettings | None = None, *, engine=None) -> FastAPI:
    settings = settings or BackendSettings.from_env()
    engine = engine or make_engine(settings.database_url)
    initialize_schema(engine)
    app = FastAPI(title="University Copilot Backend", version=settings.service_version)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.add_middleware(ReasoningBodyLimitMiddleware)
    app.add_exception_handler(RequestValidationError, safe_validation_error)
    for router in (health.router, activation.router, me.router, jobs.router, credits.router,
                   transcriptions.router, reasoning.router):
        app.include_router(router)
    return app
