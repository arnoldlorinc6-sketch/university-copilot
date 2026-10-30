"""Optional TOTP QR import, preview, and secure-storage API."""
from .decode import decode_totp_from_image, decode_totp_from_crop
from .models import (TotpConfig, TotpImportResult, TotpImportStatus, TotpPreview,
                     TotpValidationError)
from .service import validate_totp_config, generate_totp_preview
from .storage import (WindowsTotpCredentialStore, TotpStorageError,
                      has_neptun_totp_secret, save_neptun_totp_config,
                      load_neptun_totp_config, delete_neptun_totp_config)
from .auto_login import TotpCodeDecision, TotpCodeProvider

__all__ = ('decode_totp_from_image', 'decode_totp_from_crop', 'validate_totp_config',
           'generate_totp_preview', 'TotpConfig', 'TotpImportResult', 'TotpImportStatus',
           'WindowsTotpCredentialStore', 'TotpStorageError', 'has_neptun_totp_secret',
           'save_neptun_totp_config', 'load_neptun_totp_config', 'delete_neptun_totp_config',
           'TotpCodeDecision', 'TotpCodeProvider',
           'TotpPreview', 'TotpValidationError')
