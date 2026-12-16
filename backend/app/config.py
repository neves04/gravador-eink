"""Settings from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    """Start-up settings. The service addresses, the time zone and the secrets can also
    be set on the settings page: see runtime.py (an environment variable always wins)."""
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "/data")))
    max_upload_bytes: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "1024")) * 1024 * 1024)
    # Audio and video files uploaded on the dashboard (only their sound is kept).
    max_media_bytes: int = field(default_factory=lambda: int(_env("MAX_MEDIA_UPLOAD_MB", "4096")) * 1024 * 1024)
    media_timeout_s: float = field(default_factory=lambda: float(_env("MEDIA_TIMEOUT_S", "1800")))

    # Time allowed for the transcript after the audio was sent: base + factor x duration.
    whisper_timeout_base_s: float = field(default_factory=lambda: float(_env("WHISPER_TIMEOUT_BASE_S", "600")))
    whisper_timeout_factor: float = field(default_factory=lambda: float(_env("WHISPER_TIMEOUT_FACTOR", "1.0")))
    ollama_timeout_s: float = field(default_factory=lambda: float(_env("OLLAMA_TIMEOUT_S", "600")))

    # Markdown export (one file per note); point Obsidian or a file share at it.
    notes_dir_env: str = field(default_factory=lambda: _env("NOTES_DIR", ""))

    @property
    def notes_dir(self) -> Path:
        return Path(self.notes_dir_env) if self.notes_dir_env else self.data_dir / "notes"

    @property
    def firmware_dir(self) -> Path:
        return self.data_dir / "firmware"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "gravador.db"
