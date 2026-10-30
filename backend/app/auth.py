from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .services import ServiceError, authenticate_device


bearer = HTTPBearer(auto_error=False)


def database_session(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def current_identity(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
                     session=Depends(database_session)):
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return authenticate_device(session, credentials.credentials)
    except ServiceError:
        raise HTTPException(status_code=401, detail="Invalid or inactive device") from None

