"""Effective configuration, editable from the dashboard's settings page.

Precedence for every value: what was saved on the settings page (an empty value saved
there counts, e.g. no Ollama URL = summaries off); otherwise the environment variable
(e.g. from .env), which is only the initial value; otherwise the default. So a fresh
install needs no .env, and an install configured through .env stays editable.

Secrets:
- DEVICE_TOKEN: from the environment, or generated on first start and kept in the
  database (it can be rotated from the settings page).
- Dashboard password: DASHBOARD_PASSWORD from the environment, or set on the first-run
  page (stored as a PBKDF2 hash). Older installs without either fall back to the device
  token. With none of these, the dashboard only offers the first-run page, protected by a
  one-time code printed in the server log.
"""
import functools
import hashlib
import hmac
import logging
import os
import secrets
import threading
import zoneinfo
from importlib import resources
from pathlib import Path

from . import i18n
from .db import DB

log = logging.getLogger("config")

# key: (environment variable, default, type)
FIELDS = {
    "whisper_host": ("WHISPER_HOST", "", str),
    "whisper_port": ("WHISPER_PORT", 10300, int),
    "whisper_language": ("WHISPER_LANGUAGE", "pt", str),
    "ollama_url": ("OLLAMA_URL", "", str),
    "ollama_model": ("OLLAMA_MODEL", "", str),
    "ollama_num_ctx": ("OLLAMA_NUM_CTX", 16384, int),
    "timezone": ("TIMEZONE", "Europe/Lisbon", str),
    # Languages (see i18n.py). "" / "auto" mean: derive it (see the properties below).
    "ui_language": ("UI_LANGUAGE", "auto", str),
    "device_language": ("DEVICE_LANGUAGE", "", str),
    "summary_language": ("SUMMARY_LANGUAGE", "", str),
}
MIN_TOKEN_LEN = 16
PBKDF2_ROUNDS = 200_000


def _hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ROUNDS)
    return f"pbkdf2${PBKDF2_ROUNDS}${salt.hex()}${h.hex()}"


def _check_hash(pw: str, stored: str) -> bool:
    try:
        _, rounds, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(got.hex(), h)
    except ValueError:
        return False


@functools.lru_cache(maxsize=8)
def posix_tz(name: str) -> str:
    """POSIX TZ rule for an IANA zone, e.g. Europe/Lisbon -> WET0WEST,M3.5.0/1,M10.5.0.
    TZif files (version 2+) end with exactly this string on their last line."""
    data = b""
    try:
        data = resources.files("tzdata.zoneinfo").joinpath(*name.split("/")).read_bytes()
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        for base in zoneinfo.TZPATH:
            try:
                data = (Path(base) / name).read_bytes()
                break
            except OSError:
                continue
    if not data.startswith(b"TZif") or data[4:5] < b"2":
        return ""
    return data.rstrip(b"\n").rsplit(b"\n", 1)[-1].decode("ascii", "replace")


class Runtime:
    def __init__(self, db: DB, settings, transcriber=None, summarizer=None, inject_summarizer=False):
        self.db, self.s = db, settings
        self._fixed_t, self._fixed_llm, self._inject_llm = transcriber, summarizer, inject_summarizer
        self._lock = threading.Lock()
        self._cache: dict = {}
        self.version = 0  # bumped on every change; clients are rebuilt lazily

        env_token = os.environ.get("DEVICE_TOKEN", "")
        if env_token and len(env_token) < MIN_TOKEN_LEN:
            raise SystemExit(f"DEVICE_TOKEN must have at least {MIN_TOKEN_LEN} characters; "
                             "generate one with: openssl rand -hex 32, or remove it to let the "
                             "server generate one")
        if not env_token and not db.config_get("device_token"):
            db.config_set("device_token", secrets.token_hex(32))
            log.info("generated a device token (see the settings page)")
        self.setup_code = None
        if not self.has_password():
            self.setup_code = f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}"
            log.warning("first-time setup: open http://<this-server>:<port>/setup and enter "
                        "the code %s", self.setup_code)

    # --- plain values --------------------------------------------------------------

    def from_env(self, key: str) -> bool:
        """True while the value comes from the environment (nothing saved on the page)."""
        return bool(os.environ.get(FIELDS[key][0])) and self.db.config_get(key) is None

    def get(self, key: str):
        env, default, typ = FIELDS[key]
        saved = self.db.config_get(key)
        raw = saved if saved is not None else os.environ.get(env)
        if raw in (None, ""):
            return default
        try:
            return typ(raw)
        except ValueError:
            return default

    def update(self, values: dict) -> list[str]:
        """Saves the given values. Returns the keys whose effective value changed."""
        changed = []
        with self._lock:
            for k, v in values.items():
                if k not in FIELDS:
                    continue
                v = str(v).strip()
                if FIELDS[k][2] is int and v:
                    int(v)  # raises ValueError for the caller to report
                before = self.get(k)
                if self.db.config_get(k) != v:  # saved even when equal to .env: the page now owns it
                    self.db.config_set(k, v)
                    if self.get(k) != before:
                        changed.append(k)
            if changed:
                self.version += 1
                self._cache.clear()
        if changed:
            log.info("settings changed: %s", ", ".join(changed))
        return changed

    @property
    def timezone(self) -> str:
        return self.get("timezone")

    def ui_lang(self, accept_language: str | None) -> str:
        """Dashboard language: the setting, or the browser's preference when "auto"."""
        return i18n.normalize(self.get("ui_language")) or i18n.from_accept_language(accept_language)

    @property
    def device_lang(self) -> str:
        """Language sent to the recorders; "" lets each keep its own."""
        return i18n.normalize(self.get("device_language"))

    @property
    def summary_lang(self) -> str:
        """Language of summaries and Markdown: the setting, else the spoken language."""
        return (i18n.normalize(self.get("summary_language"))
                or i18n.normalize(self.get("whisper_language")) or i18n.DEFAULT)

    @property
    def timezone_posix(self) -> str:
        """The same zone as a POSIX TZ string, which the device's C library understands."""
        return posix_tz(self.timezone)

    # --- secrets -------------------------------------------------------------------

    @property
    def device_token(self) -> str:
        return os.environ.get("DEVICE_TOKEN") or self.db.config_get("device_token") or ""

    def token_locked(self) -> bool:
        return bool(os.environ.get("DEVICE_TOKEN"))

    def rotate_token(self) -> str:
        if self.token_locked():
            raise PermissionError("DEVICE_TOKEN is set in the environment")
        tok = secrets.token_hex(32)
        self.db.config_set("device_token", tok)
        log.warning("device token rotated: devices must be given the new token")
        return tok

    def has_password(self) -> bool:
        return bool(os.environ.get("DASHBOARD_PASSWORD") or self.db.config_get("dashboard_password_hash")
                    or os.environ.get("DEVICE_TOKEN"))

    def password_locked(self) -> bool:
        return bool(os.environ.get("DASHBOARD_PASSWORD"))

    def check_password(self, pw: str) -> bool:
        env = os.environ.get("DASHBOARD_PASSWORD")
        if env:
            return hmac.compare_digest(pw.encode(), env.encode())
        stored = self.db.config_get("dashboard_password_hash")
        if stored:
            return _check_hash(pw, stored)
        legacy = os.environ.get("DEVICE_TOKEN")  # installs from before the settings page
        return bool(legacy) and hmac.compare_digest(pw.encode(), legacy.encode())

    def set_password(self, pw: str):
        if self.password_locked():
            raise PermissionError("DASHBOARD_PASSWORD is set in the environment")
        if len(pw) < 8:
            raise ValueError("The password needs at least 8 characters.")
        self.db.config_set("dashboard_password_hash", _hash_password(pw))
        self.setup_code = None

    # --- service clients -----------------------------------------------------------

    def transcriber(self):
        """The Whisper client for the current settings, or None if not configured."""
        if self._fixed_t is not None:
            return self._fixed_t
        with self._lock:
            if "t" not in self._cache:
                from .whisper_client import WhisperClient
                host = self.get("whisper_host")
                self._cache["t"] = WhisperClient(
                    host, self.get("whisper_port"), self.get("whisper_language"),
                    self.s.whisper_timeout_base_s, self.s.whisper_timeout_factor) if host else None
            return self._cache["t"]

    def summarizer(self):
        """The Ollama client for the current settings, or None (notes stop at transcribed)."""
        if self._inject_llm:
            return self._fixed_llm
        with self._lock:
            if "llm" not in self._cache:
                from .llm import OllamaClient
                url, model = self.get("ollama_url"), self.get("ollama_model")
                self._cache["llm"] = OllamaClient(url, model, self.get("ollama_num_ctx"),
                                                  self.s.ollama_timeout_s,
                                                  self.summary_lang) if url and model else None
            return self._cache["llm"]
