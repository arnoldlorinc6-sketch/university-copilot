"""Opt-in hosted configuration; never load env files or connect during validation."""
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress

from sqlalchemy.engine import make_url


class BackendConfigurationError(ValueError):
    """Messages contain field names only, never rejected values."""


def database_url(value):
    try:
        url = make_url(value)
        if url.drivername in {'postgres', 'postgresql', 'postgresql+psycopg'}:
            url = url.set(drivername='postgresql+psycopg')
            if not url.host or not url.database:
                raise ValueError()
            # Validate the port without connecting; do not echo the input on failure.
            if url.port is not None and not 0 < url.port < 65536:
                raise ValueError()
        elif url.drivername not in {'sqlite', 'sqlite+pysqlite'}:
            raise ValueError()
        return url
    except Exception:
        raise BackendConfigurationError('Invalid UNIVERSITY_COPILOT_DATABASE_URL.') from None


def _required(name):
    raise BackendConfigurationError('Production requires valid ' + name + '.')


def validate_settings(settings):
    if type(settings.ai_execution_enabled) is not bool or settings.deployment_label not in {'local', 'staging', 'production'}:
        _required('AI execution opt-in / deployment label')
    if settings.environment not in {'development', 'production'}:
        _required('UNIVERSITY_COPILOT_BACKEND_ENV (development or production)')
    url = database_url(settings.database_url)
    if settings.environment == 'development':
        return
    if url.drivername != 'postgresql+psycopg' or not url.username or not url.password:
        _required('UNIVERSITY_COPILOT_DATABASE_URL (PostgreSQL with credentials)')
    try:
        public = urlsplit(settings.public_url or '')
        host = public.hostname
        if (public.scheme != 'https' or not host or public.username or public.password
                or public.query or public.fragment or public.path not in {'', '/'}
                or public.port not in {None, 443} or host.lower() == 'localhost'
                or host.endswith('.localhost') or any(c in settings.public_url for c in '<>\\ \t\r\n')):
            raise ValueError()
        try:
            if not ipaddress.ip_address(host).is_global:
                raise ValueError()
        except ValueError as error:
            # A domain name is valid; a non-public IP address is not.
            if ':' in host or host.replace('.', '').isdigit():
                raise error
    except Exception:
        _required('UNIVERSITY_COPILOT_PUBLIC_URL (public HTTPS origin)')
    key = settings.openai_api_key
    if settings.ai_execution_enabled and (not isinstance(key, str) or not key or not key.isascii() or any(c.isspace() for c in key)
            or any(c in key for c in '<>') or key.lower() in {'placeholder', 'replace_me', 'changeme'}):
        _required('OPENAI_API_KEY')
    if type(settings.device_token_days) is not int or settings.device_token_days <= 0:
        _required('UNIVERSITY_COPILOT_DEVICE_TOKEN_DAYS')
    positive = ('transcription_timeout_seconds', 'transcription_max_upload_bytes',
                'transcription_minimum_credits',
                'transcription_reservation_hours')
    for name in positive:
        value = getattr(settings, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
            _required(name)
        if name != 'transcription_timeout_seconds' and type(value) is not int:
            _required(name)
    rate = settings.transcription_credits_per_minute
    if type(rate) is not int or rate < 0 or (settings.ai_execution_enabled and rate == 0):
        _required('transcription_credits_per_minute')
    if settings.ai_execution_enabled and (not settings.transcription_model.strip() or
            not settings.transcription_pricing_version.strip() or
            settings.transcription_pricing_version == 'unconfigured' or
            settings.transcription_reservation_buffer_bps < 10000 or
            settings.transcription_provider_microdollars_per_minute < 0):
        _required('transcription model/pricing configuration')
    from .reasoning_config import TASKS
    if settings.ai_execution_enabled and (not settings.reasoning.pricing_version.strip() or
            any(settings.reasoning.price_for(task) is None for task in TASKS)):
        _required('UNIVERSITY_COPILOT_REASONING_PRICING_JSON and effective-model pricing/version')
    for value in vars(settings.reasoning).values():
        if isinstance(value, (int, float)) and (isinstance(value, bool) or not isfinite(value) or value <= 0):
            _required('reasoning limits')
    if not settings.temp_directory or not Path(settings.temp_directory).is_absolute():
        _required('UNIVERSITY_COPILOT_TEMP_DIRECTORY (absolute ephemeral directory)')


def prepare_temp_directory(settings):
    """Production only; no database path is created or modified here."""
    if settings.environment != 'production':
        return
    try:
        import tempfile
        path = Path(settings.temp_directory)
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryFile(dir=path):
            pass
    except Exception:
        raise BackendConfigurationError('Production temporary storage is unavailable.') from None
