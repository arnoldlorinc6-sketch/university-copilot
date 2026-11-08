"""Fail-closed guards for opt-in disposable PostgreSQL acceptance, never app startup."""
import os
import re

from sqlalchemy import text

from backend.app.deployment import database_url


def acceptance_url(raw, *, environ=None):
    env = os.environ if environ is None else environ
    if (env.get('UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE') != '1' or
            env.get('UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED') != '1'):
        raise ValueError('PostgreSQL acceptance requires explicit local opt-ins')
    url = database_url(raw)
    expected = env.get('UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE', '')
    if (url.drivername != 'postgresql+psycopg' or
            url.host not in {'127.0.0.1', 'localhost', '::1'} or
            not re.fullmatch(r'uc_8a2_test_[a-z0-9_]+', expected) or
            url.database != expected or url.query):
        raise ValueError('PostgreSQL acceptance target does not match the isolated fixture')
    return url.set(query={'connect_timeout': '5'})


def verify_database(connection, expected, *, empty=False):
    """Read-only proof before migrations; reject search_path/schema ambiguity."""
    if connection.dialect.name != 'postgresql':
        raise ValueError('PostgreSQL required; no fallback allowed')
    row = connection.execute(text(
        "SELECT current_database(), current_schema(), current_schemas(false)"
    )).one()
    if row[0] != expected or row[1] != 'public' or list(row[2]) != ['public']:
        raise ValueError('Unexpected PostgreSQL database or search path')
    if empty:
        objects = connection.scalar(text("""
            SELECT count(*) FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
              AND n.nspname NOT LIKE 'pg_toast%'
              AND c.relkind IN ('r', 'v', 'm', 'S', 'p', 'f')
        """))
        schemas = connection.scalar(text("""
            SELECT count(*) FROM pg_namespace
            WHERE nspname NOT IN ('public', 'pg_catalog', 'information_schema')
              AND nspname NOT LIKE 'pg_toast%'
              AND nspname NOT LIKE 'pg_temp_%'
        """))
        if objects or schemas:
            raise ValueError('Disposable database must have no user objects or custom schemas')
