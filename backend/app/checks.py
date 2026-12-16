"""Connection tests for the settings page. They never change any setting.

Each returns (ok, message in pt-PT, extra data)."""
import asyncio
import json
import urllib.error
import urllib.request

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info


def whisper(host: str, port: int, language: str, timeout_s: float = 5) -> tuple[bool, str, dict]:
    """Asks the Wyoming server what it offers (Describe -> Info)."""
    if not host:
        return False, "Indica o endereço do servidor Whisper.", {}

    async def ask():
        client = AsyncTcpClient(host, port)
        await asyncio.wait_for(client.connect(), timeout_s)
        try:
            await client.write_event(Describe().event())
            async with asyncio.timeout(timeout_s):
                while True:
                    ev = await client.read_event()
                    if ev is None:
                        raise ConnectionError("o servidor fechou a ligação")
                    if Info.is_type(ev.type):
                        return Info.from_event(ev)
        finally:
            await client.disconnect()

    try:
        info = asyncio.run(ask())
    except (OSError, asyncio.TimeoutError, ConnectionError) as e:
        return False, f"Não foi possível ligar a {host}:{port} ({type(e).__name__}: {e}). " \
                      "Confirma o endereço e a porta (Wyoming usa TCP, não HTTP).", {}
    models = [m for p in (info.asr or []) for m in (p.models or [])]
    if not models:
        return False, "Ligou, mas o servidor não anuncia nenhum modelo de transcrição (ASR). " \
                      "É mesmo um servidor Whisper Wyoming?", {}
    names = ", ".join(m.name for m in models)
    langs = {lang for m in models for lang in (m.languages or [])}
    if langs and language not in langs:
        return False, f"Ligou ({names}), mas o modelo não indica suporte para a língua " \
                      f"'{language}'.", {"models": names}
    return True, f"Ligado. Modelo: {names}.", {"models": names}


def _get_json(url: str, timeout_s: float):
    with urllib.request.urlopen(url, timeout=timeout_s) as r:
        return json.load(r)


def ollama(url: str, model: str, num_ctx: int, timeout_s: float = 5) -> tuple[bool, str, dict]:
    """Lists the models, checks the chosen one exists and whether it is loaded with the
    same context size (a different num_ctx makes Ollama reload it)."""
    if not url:
        return False, "Indica o URL do Ollama (por exemplo http://192.168.1.10:11434).", {}
    url = url.rstrip("/")
    try:
        tags = _get_json(f"{url}/api/tags", timeout_s)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, f"Não foi possível ligar a {url} ({e}). Confirma o URL e a porta.", {}
    models = sorted(m["name"] for m in tags.get("models", []))
    extra = {"models": models}
    if not models:
        return False, "Ligou, mas o Ollama não tem modelos instalados (ollama pull <modelo>).", extra
    if not model:
        return True, f"Ligado. Escolhe um dos {len(models)} modelos.", extra
    if model not in models:
        return False, f"Ligou, mas o modelo '{model}' não está instalado no Ollama.", extra
    msg = f"Ligado. Modelo '{model}' instalado."
    try:
        loaded = {m["name"]: m for m in _get_json(f"{url}/api/ps", timeout_s).get("models", [])}
    except (urllib.error.URLError, OSError, ValueError):
        loaded = {}
    m = loaded.get(model)
    if m and m.get("context_length") and m["context_length"] != num_ctx:
        msg += (f" Atenção: está carregado com contexto {m['context_length']} e aqui está "
                f"{num_ctx}; ao usar este valor o Ollama recarrega o modelo.")
    elif m:
        msg += " Já está carregado em memória."
    return True, msg, extra
