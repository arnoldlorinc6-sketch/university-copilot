from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str):
    from .deployment import database_url as parse_database_url
    url = parse_database_url(database_url)
    sqlite = url.get_backend_name() == 'sqlite'
    options = {"check_same_thread": False, "timeout": 30} if sqlite else {}
    # Financial row-lock reads require fresh snapshots after waiting for a writer.
    extra = {} if sqlite else {'isolation_level': 'READ COMMITTED'}
    engine = create_engine(url, connect_args=options, pool_pre_ping=True, hide_parameters=True, **extra)
    if sqlite:
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def initialize_schema(engine) -> None:
    from . import models  # noqa: F401 - registers declarative models
    Base.metadata.create_all(engine)


def prepare_schema(engine, settings):
    if settings.environment == 'development':
        initialize_schema(engine)
        return
    # Hosted startup is read-only. Operators run Alembic separately, never here.
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from .migrations import migration_config
    from .deployment import BackendConfigurationError
    from sqlalchemy import inspect
    from . import models  # noqa: F401
    try:
        heads = set(ScriptDirectory.from_config(migration_config()).get_heads())
        with engine.connect() as connection:
            current = set(MigrationContext.configure(connection).get_current_heads())
            tables = set(inspect(connection).get_table_names())
        if not heads or current != heads or not set(Base.metadata.tables).issubset(tables):
            raise ValueError()
    except Exception:
        raise BackendConfigurationError('Production schema is unavailable or not at the Alembic head; migrate explicitly.') from None


@contextmanager
def transaction(session_factory):
    session = session_factory()
    try:
        with session.begin():
            yield session
    finally:
        session.close()
