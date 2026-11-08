"""Offline guards: no database connection, Railway credentials or paid provider."""
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import URL

from backend.postgres_acceptance import acceptance_url, verify_database


ENV = dict(UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE='1',
           UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED='1',
           UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE='uc_8a2_test_safety')
TARGET = URL.create('postgresql+psycopg', username='fixture', password='a@%:/secret',
                    host='127.0.0.1', port=15432, database='uc_8a2_test_safety')


def test_safe_target_encodes_special_characters_without_changing_credentials():
    url = acceptance_url(TARGET.render_as_string(hide_password=False), environ=ENV)
    assert url.password == TARGET.password
    assert url.query == {'connect_timeout': '5'}


@pytest.mark.parametrize('change', [
    {'UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE': '0'},
    {'UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED': '0'},
    {'UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE': ''},
    {'UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE': 'railway'},
    {'UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE': 'uc_8a2_test_other'},
])
def test_missing_optin_or_exact_identity_is_rejected_before_connection(change):
    with pytest.raises(ValueError):
        acceptance_url(TARGET, environ={**ENV, **change})


@pytest.mark.parametrize('change', [
    {'drivername': 'sqlite', 'host': None},
    {'host': 'postgres.railway.internal'},
    {'database': 'railway'},
    {'query': {'options': '-csearch_path=public'}},
])
def test_nonpostgres_remote_or_unexpected_target_is_rejected(change):
    with pytest.raises(ValueError):
        acceptance_url(TARGET.set(**change), environ=ENV)


class ReadOnlyFixture:
    dialect = SimpleNamespace(name='postgresql')

    def __init__(self, identity=('uc_8a2_test_safety', 'public', ['public']), counts=(0, 0)):
        self.identity = identity
        self.counts = iter(counts)

    def execute(self, statement):
        assert str(statement).lstrip().startswith('SELECT')
        return SimpleNamespace(one=lambda: self.identity)

    def scalar(self, statement):
        assert str(statement).lstrip().startswith('SELECT')
        return next(self.counts)


@pytest.mark.parametrize('identity', [
    ('railway', 'public', ['public']),
    ('uc_8a2_test_safety', 'custom', ['custom', 'public']),
    ('uc_8a2_test_safety', 'public', ['public', 'extra']),
])
def test_actual_server_identity_and_search_path_are_verified(identity):
    with pytest.raises(ValueError):
        verify_database(ReadOnlyFixture(identity), 'uc_8a2_test_safety', empty=True)


@pytest.mark.parametrize('counts', [(1, 0), (0, 1)])
def test_objects_or_custom_schemas_refuse_migration(counts):
    with pytest.raises(ValueError):
        verify_database(ReadOnlyFixture(counts=counts), 'uc_8a2_test_safety', empty=True)


def test_empty_isolated_database_passes_only_readonly_checks():
    verify_database(ReadOnlyFixture(), 'uc_8a2_test_safety', empty=True)
