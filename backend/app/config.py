"""Settings from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "/data")))
    # Shared secret the device sends as "Authorization: Bearer <token>".
    device_token: str = field(default_factory=lambda: _env("DEVICE_TOKEN", ""))
    max_upload_bytes: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "1024")) * 1024 * 1024)

    # External Whisper server speaking the Wyoming protocol over TCP.
    whisper_host: str = field(default_factory=lambda: _env("WHISPER_HOST", ""))
    whisper_port: int = field(default_factory=lambda: int(_env("WHISPER_PORT", "10300")))
    whisper_language: str = field(default_factory=lambda: _env("WHISPER_LANGUAGE", "pt"))
    # Time allowed for the transcript after the audio was sent: base + factor x duration.
    whisper_timeout_base_s: float = field(default_factory=lambda: float(_env("WHISPER_TIMEOUT_BASE_S", "600")))
    whisper_timeout_factor: float = field(default_factory=lambda: float(_env("WHISPER_TIMEOUT_FACTOR", "1.0")))

    # External Ollama server. Without OLLAMA_URL notes stop at "transcribed".
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", ""))
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", ""))
    # Must match the context the model is loaded with on the server, or Ollama reloads it.
    ollama_num_ctx: int = field(default_factory=lambda: int(_env("OLLAMA_NUM_CTX", "16384")))
    ollama_timeout_s: float = field(default_factory=lambda: float(_env("OLLAMA_TIMEOUT_S", "600")))

    # Dashboard login (HTTP Basic, any user name). Falls back to DEVICE_TOKEN if unset.
    dashboard_password: str = field(default_factory=lambda: _env("DASHBOARD_PASSWORD", ""))
    # Time zone for dates in the dashboard and in Markdown file names.
    timezone: str = field(default_factory=lambda: _env("TIMEZONE", "Europe/Lisbon"))
    # Markdown export (one file per note); point Obsidian or a file share at it.
    notes_dir_env: str = field(default_factory=lambda: _env("NOTES_DIR", ""))

    @property
    def notes_dir(self) -> Path:
        return Path(self.notes_dir_env) if self.notes_dir_env else self.data_dir / "notes"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "gravador.db"
