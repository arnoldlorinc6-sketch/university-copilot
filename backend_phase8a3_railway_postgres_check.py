"""Disposable Railway PostgreSQL acceptance through an existing loopback tunnel.

Credentials stay in memory/child environment, never argv, dotenv files or reports.
No backend deployment, provider request, pilot configuration or SQLite access.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import uuid

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL

from backend.app.db import make_engine
from backend.postgres_acceptance import acceptance_url, verify_database


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='Explicitly authorize one disposable database run')
    parser.add_argument('--port', type=int, default=15432)
    parser.add_argument('--service', default='Postgres')
    parser.add_argument('--environment', default='production')
    parser.add_argument('--project', required=True, help='Explicit Railway project ID, never rely on a cwd link')
    parser.add_argument('--railway-cli', help='Path to an existing native Railway CLI executable')
    args = parser.parse_args()
    if not args.run or not 0 < args.port < 65536:
        parser.error('--run and a valid loopback tunnel port are required')
    cli = args.railway_cli or shutil.which('railway')
    if not cli:
        raise ValueError('Railway CLI unavailable; supply --railway-cli')
    with socket.create_connection(('127.0.0.1', args.port), timeout=5):
        pass
    print(f'Loopback tunnel reachable: 127.0.0.1:{args.port}', flush=True)
    response = subprocess.run([cli, 'variable', 'list', '--service', args.service,
        '--environment', args.environment, '--project', args.project, '--json'],
        capture_output=True, text=True, timeout=40)
    if response.returncode:
        raise ValueError('Railway variables unavailable; no database writes attempted')
    variables = json.loads(response.stdout)
    if not all(isinstance(variables.get(k), str) and variables[k]
               for k in ('PGUSER', 'PGPASSWORD', 'PGDATABASE')):
        raise ValueError('Required PostgreSQL credentials unavailable; no database writes attempted')
    connection_args = dict(host='127.0.0.1', port=args.port,
        user=variables['PGUSER'], password=variables['PGPASSWORD'],
        dbname=variables['PGDATABASE'], connect_timeout=5)
    name = 'uc_8a2_test_8a3_' + datetime.now(timezone.utc).strftime('%Y%m%d') + '_' + uuid.uuid4().hex[:12]
    child_env = dict(os.environ)
    # Test app settings are explicit; real provider credentials must not reach tests.
    for key in list(child_env):
        if key.startswith(('OPENAI_', 'UNIVERSITY_COPILOT_')) or key == 'DATABASE_URL':
            child_env.pop(key)
    child_env.update(UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE='1',
        UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED='1',
        UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE=name)
    target = URL.create('postgresql+psycopg', username=variables['PGUSER'],
        password=variables['PGPASSWORD'], host='127.0.0.1', port=args.port, database=name)
    acceptance_url(target, environ=child_env)  # Explicit opt-in and exact-name guard BEFORE CREATE.
    report = ROOT / '.staging' / 'phase8a3' / name
    report.mkdir(parents=True, exist_ok=False)
    created = False
    oid = None
    summary = dict(database=name, isolated=True, tunnel_port=args.port, cleanup='not_created')
    try:
        with psycopg.connect(**connection_args, autocommit=True) as admin:
            admin.read_only = True
            identity = admin.execute("SELECT current_database(), current_user, current_setting('server_version'), "
                "(SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname=current_user)").fetchone()
            if identity[0] != variables['PGDATABASE'] or identity[1] != variables['PGUSER'] or not identity[3]:
                raise ValueError('Read-only server identity/creation-permission check failed')
            if admin.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,)).fetchone():
                raise ValueError('Generated database already exists; refusing all writes')
            summary.update(server_version=identity[2], current_user=identity[1])
            print('Read-only identity verified; PostgreSQL ' + identity[2], flush=True)
            # New random name has no existing database; source DB is never migrated.
            admin.read_only = False
            admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(name)))
            created = True
            oid = admin.execute('SELECT oid FROM pg_database WHERE datname=%s AND datdba=(SELECT oid FROM pg_roles WHERE rolname=current_user)', (name,)).fetchone()[0]
        engine = make_engine(acceptance_url(target, environ=child_env))
        try:
            with engine.connect() as connection:
                verify_database(connection, name, empty=True)
        finally:
            engine.dispose()
        print('Isolated NEW EMPTY target verified: ' + name, flush=True)
        child_env['UNIVERSITY_COPILOT_POSTGRES_TEST_URL'] = target.render_as_string(hide_password=False)
        command = [sys.executable, '-B', '-m', 'pytest', '-v', '-rs', '--tb=short',
            '-p', 'no:cacheprovider', '--basetemp', str(report / 'pytest-temp'),
            'tests/test_backend_phase8a2_postgres.py']
        result = subprocess.run(command, cwd=ROOT, env=child_env,
            capture_output=True, text=True, timeout=600)
        output = result.stdout + result.stderr
        # Defensive redaction if a dependency unexpectedly includes connection material.
        for secret in (target.render_as_string(hide_password=False), variables['PGPASSWORD'],
                       str(target).split('@')[0]):
            output = output.replace(secret, '[REDACTED]')
        (report / 'pytest.txt').write_text(output, encoding='utf-8')
        print(output, end='', flush=True)
        summary['pytest_exit_code'] = result.returncode
        return result.returncode
    finally:
        if created:
            with psycopg.connect(**connection_args, autocommit=True) as admin:
                observed = admin.execute('SELECT oid, datdba=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_database WHERE datname=%s', (name,)).fetchone()
                if oid is None or observed != (oid, True):
                    summary['cleanup'] = 'refused_identity_changed'
                    raise ValueError('Cleanup identity changed; temporary database preserved for inspection')
                # No FORCE, connection termination, service/project deletion or other DB cleanup.
                admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
                summary['cleanup'] = 'dropped_exact_created_database'
                print('Cleaned up only created target: ' + name, flush=True)
        (report / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        print('Non-secret evidence: ' + str(report.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        # Do not print driver/subprocess messages, which may contain connection material.
        print('PostgreSQL acceptance stopped safely; exception type: ' + type(error).__name__)
        raise SystemExit(1) from None
