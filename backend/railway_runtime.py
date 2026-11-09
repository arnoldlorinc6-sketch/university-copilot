"""Explicit keyless staging launcher/operator entrypoint; never load local dotenv."""
import argparse
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import ssl
import sys

from sqlalchemy import text

from backend.app.config import BackendSettings
from backend.app.db import make_engine, prepare_schema
from backend.app.deployment import BackendConfigurationError, database_url, prepare_temp_directory


# Uvicorn also counts idle connections against limit_concurrency. Reclaim edge
# keep-alive sockets promptly without increasing the active-work/resource budget.
STAGING_KEEP_ALIVE_SECONDS = 1


class SafeFormatter(logging.Formatter):
    def format(self, record):
        # No interpolated messages, exception values, URLs, headers, IDs or bodies.
        result = {'level': record.levelname, 'event': 'backend_runtime'}
        if record.name.startswith('uvicorn') and record.msg == 'Exceeded concurrency limit.' and not record.args:
            result['event'] = 'http_concurrency_rejected'
        if record.exc_info and record.exc_info[0]:
            result['exception_type'] = record.exc_info[0].__name__
        return json.dumps(result)


def configure_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ('uvicorn', 'uvicorn.error', 'uvicorn.access', 'sqlalchemy.engine'):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True


def staging_settings():
    if (os.getenv('UNIVERSITY_COPILOT_BACKEND_ENV') != 'production' or
            os.getenv('UNIVERSITY_COPILOT_DEPLOYMENT_LABEL') != 'staging' or
            os.getenv('UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED') != '0'):
        raise BackendConfigurationError('Hosted staging requires explicit production mode, staging label and AI disabled.')
    settings = BackendSettings.from_env()
    url = database_url(settings.database_url)
    expected = os.getenv('UNIVERSITY_COPILOT_EXPECTED_DATABASE')
    if (url.drivername != 'postgresql+psycopg' or not url.host.endswith('.railway.internal')
            or not expected or url.database != expected or
            set(url.query) - {'sslmode', 'connect_timeout'}):
        raise BackendConfigurationError('Staging requires the private Railway PostgreSQL endpoint and exact expected database.')
    query = {'sslmode': 'require', 'connect_timeout': '5'}
    root_cert = os.getenv('UNIVERSITY_COPILOT_DATABASE_SSL_ROOT_CERT')
    if root_cert:
        path = Path(root_cert)
        try:
            if not path.is_absolute() or not path.is_file():
                raise ValueError()
            ssl.create_default_context(cafile=str(path))
        except (ValueError, OSError, ssl.SSLError):
            raise BackendConfigurationError('Staging requires a valid absolute database CA certificate file.') from None
        query.update(sslmode='verify-full', sslrootcert=str(path))
    # Existing deployments remain encrypted until approved CA delivery is configured.
    url = url.set(query=query)
    if settings.transcription_timeout_seconds > 120 or settings.reasoning.timeout_seconds > 120:
        raise BackendConfigurationError('Staging provider timeout must not exceed 120 seconds.')
    return replace(settings, database_url=url.render_as_string(hide_password=False))


def verify_target(engine, settings):
    with engine.connect() as connection:
        identity = connection.execute(text(
            'SELECT current_database(), current_user, current_schema(), current_schemas(false)'
        )).one()
    url = database_url(settings.database_url)
    if (engine.dialect.name != 'postgresql' or identity[0] != url.database or
            identity[1] != url.username or identity[2] != 'public' or list(identity[3]) != ['public']):
        raise BackendConfigurationError('Staging PostgreSQL identity/search path does not match the explicit target.')


def cleanup_orphan_audio(settings):
    """Only a dedicated single-process staging container's known audio copies."""
    directory = Path(settings.temp_directory)
    candidates = list(directory.glob('uc-transcription-*'))
    if len(candidates) > 1000 or any(p.is_symlink() or not p.is_file() for p in candidates):
        raise BackendConfigurationError('Staging audio sweep requires operator inspection.')
    for path in candidates:
        path.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('serve', 'migrate', 'admin'))
    parser.add_argument('--confirm-staging-target', action='store_true')
    parser.add_argument('admin_args', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    settings = staging_settings()
    port = None
    if args.action == 'serve':
        try:
            port = int(os.environ['PORT'])
            if not 0 < port < 65536:
                raise ValueError()
        except (ValueError, KeyError):
            raise BackendConfigurationError('Railway must supply a valid PORT.') from None
    elif not args.confirm_staging_target:
        raise BackendConfigurationError('Operator commands require --confirm-staging-target before the action.')
    engine = make_engine(settings.database_url)
    try:
        verify_target(engine, settings)
        if args.action == 'migrate':
            from alembic import command
            from backend.app.migrations import migration_config
            command.upgrade(migration_config(database_url(settings.database_url)), 'head')
            prepare_schema(engine, settings)
            print('Staging schema verified at migration head.')
        elif args.action == 'admin':
            prepare_schema(engine, settings)
            from backend.admin import main as admin_main, parser as admin_parser
            arguments = args.admin_args
            if arguments[:1] == ['--']:
                arguments = arguments[1:]
            if admin_parser().parse_args(arguments).database_url is not None:
                raise BackendConfigurationError('Staging admin cannot override the verified database target.')
            # Existing CLI reads only this process's explicitly guarded environment.
            os.environ['UNIVERSITY_COPILOT_DATABASE_URL'] = settings.database_url
            return admin_main(arguments)
        else:
            prepare_temp_directory(settings)
            cleanup_orphan_audio(settings)
            import tempfile
            tempfile.tempdir = settings.temp_directory
            from backend.app.main import create_app
            app = create_app(settings, engine=engine)
            import uvicorn
            uvicorn.run(app, host='0.0.0.0', port=port, workers=1,
                limit_concurrency=8, timeout_keep_alive=STAGING_KEEP_ALIVE_SECONDS, timeout_graceful_shutdown=150,
                access_log=False, proxy_headers=False, log_config=None)
    finally:
        engine.dispose()
    return 0


if __name__ == '__main__':
    configure_logging()
    try:
        raise SystemExit(main())
    except Exception:
        # Driver/validation exceptions must never expose connection strings or inputs.
        print('Staging command failed; verify mode, target, schema and required settings.', file=sys.stderr)
        raise SystemExit(1) from None
