"""Explicit operator-only migrations; never discover dotenv or the pilot URL."""
import os

from alembic import context
from sqlalchemy import inspect

from backend.app.db import Base, make_engine
from backend.app import models  # noqa: F401
from backend.app.deployment import BackendConfigurationError, database_url


config = context.config
target_metadata = Base.metadata
raw_url = config.attributes.get('database_url') or os.getenv('UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL')
if not raw_url:
    raise BackendConfigurationError('Set an explicit UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL; no default database is used.')
url = database_url(raw_url)
if url.get_backend_name() == 'sqlite' and os.getenv('UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION') != '1':
    raise BackendConfigurationError('SQLite migrations require explicit disposable-test opt-in; existing pilot databases must not be migrated.')


if context.is_offline_mode():
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={'paramstyle': 'named'}, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    # Tests may supply an already-open disposable connection. CLI creates its own.
    connection = config.attributes.get('connection')
    engine = None
    try:
        if connection is None:
            engine = make_engine(url)
            connection = engine.connect()
        tables = set(inspect(connection).get_table_names())
        if tables - {'alembic_version'} and 'alembic_version' not in tables:
            raise BackendConfigurationError('Refusing an unversioned existing schema; use a new empty database, not the pilot database.')
        # Inspection starts a SQLAlchemy transaction. End it before Alembic owns DDL.
        if engine is not None:
            connection.rollback()
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    finally:
        if engine is not None:
            connection.close()
            engine.dispose()
