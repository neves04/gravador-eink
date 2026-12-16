"""Connection tests for the settings page. They never change any setting.

Each returns (ok, message, extra data); `_` translates the message (see i18n.py)."""
import asyncio
import json
import urllib.error
import urllib.request

from .i18n import Translator, translator

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info


def whisper(host: str, port: int, language: str, timeout_s: float = 5,
            _: Translator = translator("en")) -> tuple[bool, str, dict]:
    """Asks the Wyoming server what it offers (Describe -> Info)."""
    if not host:
        return False, _("Enter the Whisper server's address."), {}

    async def ask():
        client = AsyncTcpClient(host, port)
        await asyncio.wait_for(client.connect(), timeout_s)
        try:
            await client.write_event(Describe().event())
            async with asyncio.timeout(timeout_s):
                while True:
                    ev = await client.read_event()
                    if ev is None:
                        raise ConnectionError(_("the server closed the connection"))
                    if Info.is_type(ev.type):
                        return Info.from_event(ev)
        finally:
            await client.disconnect()

    try:
        info = asyncio.run(ask())
    except (OSError, asyncio.TimeoutError, ConnectionError) as e:
        return False, _("Could not connect to {host}:{port} ({error}). Check the address and port "
                        "(Wyoming uses TCP, not HTTP).", host=host, port=port,
                        error=f"{type(e).__name__}: {e}"), {}
    models = [m for p in (info.asr or []) for m in (p.models or [])]
    if not models:
        return False, _("Connected, but the server announces no speech-to-text (ASR) model. Is it "
                        "a Wyoming Whisper server?"), {}
    names = ", ".join(m.name for m in models)
    langs = {lang for m in models for lang in (m.languages or [])}
    if langs and language not in langs:
        return False, _("Connected ({names}), but the model does not list the language '{lang}'.",
                        names=names, lang=language), {"models": names}
    return True, _("Connected. Model: {names}.", names=names), {"models": names}


def _get_json(url: str, timeout_s: float):
    with urllib.request.urlopen(url, timeout=timeout_s) as r:
        return json.load(r)


def ollama(url: str, model: str, num_ctx: int, timeout_s: float = 5,
           _: Translator = translator("en")) -> tuple[bool, str, dict]:
    """Lists the models, checks the chosen one exists and whether it is loaded with the
    same context size (a different num_ctx makes Ollama reload it)."""
    if not url:
        return False, _("Enter the Ollama URL (e.g. http://192.168.1.10:11434)."), {}
    url = url.rstrip("/")
    try:
        tags = _get_json(f"{url}/api/tags", timeout_s)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, _("Could not connect to {url} ({error}). Check the URL and port.", url=url, error=e), {}
    models = sorted(m["name"] for m in tags.get("models", []))
    extra = {"models": models}
    if not models:
        return False, _("Connected, but Ollama has no models installed (ollama pull <model>)."), extra
    if not model:
        return True, _("Connected. Choose one of the {n} models.", n=len(models)), extra
    if model not in models:
        return False, _("Connected, but the model '{model}' is not installed in Ollama.", model=model), extra
    msg = _("Connected. Model '{model}' installed.", model=model)
    try:
        loaded = {m["name"]: m for m in _get_json(f"{url}/api/ps", timeout_s).get("models", [])}
    except (urllib.error.URLError, OSError, ValueError):
        loaded = {}
    m = loaded.get(model)
    if m and m.get("context_length") and m["context_length"] != num_ctx:
        msg += _(" Note: it is loaded with context {loaded} and this page says {ctx}; using this "
                 "value makes Ollama reload the model.", loaded=m["context_length"], ctx=num_ctx)
    elif m:
        msg += _(" Already loaded in memory.")
    return True, msg, extra
