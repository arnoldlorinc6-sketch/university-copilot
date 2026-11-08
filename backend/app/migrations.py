"""Migration configuration never defaults to the pilot database."""
from pathlib import Path


def migration_config(url=None):
    from alembic.config import Config
    config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
    if url is not None:
        # Avoid interpolation of passwords containing % and never log this value.
        config.attributes['database_url'] = url
    return config
