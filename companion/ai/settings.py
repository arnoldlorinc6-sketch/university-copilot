"""Non-secret local AI preferences. Consent is never inferred from environment."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import tempfile


@dataclass(frozen=True)
class AISettings:
    mode: str = 'hybrid'
    paid_fallback: bool = False


class AISettingsStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else Path.home() / '.university_copilot' / 'ai_settings.json'

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if (set(raw) != {'mode', 'paid_fallback'} or raw['mode'] not in {'hybrid', 'api_only'}
                    or type(raw['paid_fallback']) is not bool):
                return AISettings()
            return AISettings(**raw)
        except (OSError, ValueError, TypeError):
            return AISettings()

    def save(self, settings):
        if settings.mode not in {'hybrid', 'api_only'} or type(settings.paid_fallback) is not bool:
            raise ValueError('Invalid AI preferences.')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        name = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             delete=False) as stream:
                name = stream.name
                json.dump(asdict(settings), stream)
            os.replace(name, self.path)
        finally:
            if name and Path(name).exists():
                Path(name).unlink()
