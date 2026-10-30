"""Strict TOTP validation and code preview; no persistence or logging."""
import base64
import binascii
from datetime import datetime, timezone
import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import pyotp

from .models import TotpConfig, TotpPreview, TotpImportStatus, TotpValidationError


ALGORITHMS = {'SHA1': hashlib.sha1, 'SHA256': hashlib.sha256, 'SHA512': hashlib.sha512}


def _valid_base32(secret):
    try:
        value = secret.strip().replace(' ', '').upper()
        if not value:
            return False
        base64.b32decode(value + '=' * ((8 - len(value) % 8) % 8), casefold=True)
        return True
    except (ValueError, TypeError, binascii.Error):
        return False


def validate_totp_config(uri):
    """Parse a standard enrollment URI or raise a sanitized validation error."""
    if not isinstance(uri, str) or len(uri) > 16_384:
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG)
    try:
        parsed = urlsplit(uri)
    except ValueError:
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG) from None
    if parsed.scheme.casefold() != 'otpauth' or parsed.netloc.casefold() != 'totp':
        raise TotpValidationError(TotpImportStatus.NOT_TOTP)
    if not parsed.path or parsed.path == '/':
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG)
    parameters = parse_qs(parsed.query, keep_blank_values=True)
    algorithm_hint = parameters.get('algorithm', ['SHA1'])
    if len(algorithm_hint) != 1:
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG)
    if algorithm_hint[0].upper() not in ALGORITHMS:
        raise TotpValidationError(TotpImportStatus.UNSUPPORTED_CONFIG)
    for key, default, valid in (('digits', 6, lambda number: number == 6),
                                ('period', 30, lambda number: 1 <= number <= 300)):
        values = parameters.get(key, [str(default)])
        try:
            number = int(values[0])
        except (ValueError, TypeError):
            raise TotpValidationError(TotpImportStatus.INVALID_CONFIG) from None
        if len(values) != 1:
            raise TotpValidationError(TotpImportStatus.INVALID_CONFIG)
        if not valid(number):
            raise TotpValidationError(TotpImportStatus.UNSUPPORTED_CONFIG)
    try:
        value = pyotp.parse_uri(uri)
    except (ValueError, TypeError, KeyError):
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG) from None
    if not isinstance(value, pyotp.TOTP):
        raise TotpValidationError(TotpImportStatus.NOT_TOTP)
    secret = getattr(value, 'secret', '')
    if not _valid_base32(secret):
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG)
    digits = getattr(value, 'digits', 0)
    period = getattr(value, 'interval', 0)
    try:
        algorithm = value.digest().name.upper()
    except Exception:
        algorithm = ''
    if digits != 6 or algorithm not in ALGORITHMS or not isinstance(period, int) or not 1 <= period <= 300:
        raise TotpValidationError(TotpImportStatus.UNSUPPORTED_CONFIG)
    try:
        value.at(0)
    except Exception:
        raise TotpValidationError(TotpImportStatus.INVALID_CONFIG) from None
    return TotpConfig(secret.strip().replace(' ', '').upper(), getattr(value, 'issuer', '') or '',
                      getattr(value, 'name', '') or '', digits, period, algorithm)


def generate_totp_preview(config, timestamp=None):
    if not isinstance(config, TotpConfig):
        raise TypeError('A validated TotpConfig is required.')
    moment = time.time() if timestamp is None else timestamp.timestamp() if isinstance(timestamp, datetime) else float(timestamp)
    if moment < 0:
        raise ValueError('Timestamp must be non-negative.')
    digest = ALGORITHMS.get(config.algorithm)
    if digest is None or config.digits != 6 or not 1 <= config.period <= 300 or not _valid_base32(config.secret):
        raise TotpValidationError(TotpImportStatus.UNSUPPORTED_CONFIG)
    counter_end = (int(moment) // config.period + 1) * config.period
    code = pyotp.TOTP(config.secret, digits=config.digits, interval=config.period, digest=digest).at(moment)
    return TotpPreview(code, max(1, counter_end - int(moment)), datetime.fromtimestamp(counter_end, timezone.utc))
