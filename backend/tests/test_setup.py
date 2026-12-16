"""Phase 7: install without a .env, first-run page, settings page, firmware for OTA."""
import hashlib
import importlib.util
import pathlib
import struct

import pytest
from fastapi.testclient import TestClient

from app import checks, firmware
from app.config import Settings
from app.main import create_app

SAME = {"Origin": "http://testserver"}
ENV_KEYS = ("DEVICE_TOKEN", "DASHBOARD_PASSWORD", "WHISPER_HOST", "WHISPER_PORT", "OLLAMA_URL",
            "OLLAMA_MODEL", "TIMEZONE")

_sim = importlib.util.spec_from_file_location(
    "sim", pathlib.Path(__file__).parent.parent / "tools" / "simulate_device.py")
sim = importlib.util.module_from_spec(_sim)
_sim.loader.exec_module(sim)


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A brand-new install: no environment variables at all."""
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    app = create_app(Settings(), start_worker=False)
    return TestClient(app, headers={"Accept-Language": "pt-PT"}), app


def setup(client, app, pw="uma-password-boa"):
    code = app.state.runtime.setup_code
    r = client.post("/setup", data={"code": code, "pw1": pw, "pw2": pw}, headers=SAME,
                    follow_redirects=False)
    assert r.status_code == 303
    return ("eu", pw)


def bearer(app):
    return {"Authorization": f"Bearer {app.state.runtime.device_token}"}


def test_starts_without_any_configuration(fresh):
    client, app = fresh
    rt = app.state.runtime
    assert len(rt.device_token) == 64 and rt.setup_code
    assert client.get("/healthz").json() == {"ok": True}
    # the device can already upload; notes wait for Whisper to be configured
    data = sim.make_wav(0.3)
    r = client.put("/api/v1/recordings/n1", content=data, headers={
        **bearer(app), "X-Content-SHA256": hashlib.sha256(data).hexdigest()})
    assert r.status_code == 201
    assert app.state.worker.stages == () and not app.state.worker.run_once()
    rt.update({"whisper_host": "whisper.lan"})
    assert app.state.worker.stages == ("queued",)


def test_token_survives_restart(tmp_path, monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    t1 = create_app(Settings(), start_worker=False).state.runtime.device_token
    t2 = create_app(Settings(), start_worker=False).state.runtime.device_token
    assert t1 == t2


def test_first_run_page(fresh):
    client, app = fresh
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/setup"
    assert "Configuração inicial" in client.get("/setup").text
    bad = client.post("/setup", data={"code": "0000-0000", "pw1": "abcdefgh", "pw2": "abcdefgh"},
                      headers=SAME)
    assert bad.status_code == 403 and "Código errado" in bad.text
    short = client.post("/setup", data={"code": app.state.runtime.setup_code, "pw1": "abc", "pw2": "abc"},
                        headers=SAME)
    assert short.status_code == 400
    cross = client.post("/setup", data={"code": app.state.runtime.setup_code, "pw1": "abcdefgh",
                                        "pw2": "abcdefgh"}, headers={"Origin": "http://evil.example"})
    assert cross.status_code == 403
    login = setup(client, app)
    assert app.state.runtime.setup_code is None
    assert client.get("/setup", follow_redirects=False).status_code == 303  # done once
    assert client.get("/settings", auth=login).status_code == 200
    assert client.get("/settings", auth=("eu", "errada!!")).status_code == 401


def test_too_many_wrong_codes_issue_a_new_one(fresh):
    client, app = fresh
    first = app.state.runtime.setup_code
    for _ in range(10):
        client.post("/setup", data={"code": "1", "pw1": "abcdefgh", "pw2": "abcdefgh"}, headers=SAME)
    assert app.state.runtime.setup_code != first


def test_settings_save_and_test_services(fresh, monkeypatch):
    client, app = fresh
    login = setup(client, app)
    calls = []
    monkeypatch.setattr(checks, "whisper", lambda h, p, l, *a: calls.append((h, p, l)) or (True, "Ligado. Modelo: turbo.", {}))
    monkeypatch.setattr(checks, "ollama", lambda u, m, c, *a: (True, "Ligado.", {"models": ["a:1", "b:2"]}))
    r = client.post("/settings/whisper", auth=login, headers=SAME,
                    data={"action": "test", "whisper_host": "10.0.0.5", "whisper_port": "10300",
                          "whisper_language": "pt"})
    assert "Modelo: turbo" in r.text and app.state.runtime.get("whisper_host") == ""  # test only
    r = client.post("/settings/whisper", auth=login, headers=SAME,
                    data={"action": "save", "whisper_host": "10.0.0.5", "whisper_port": "10301",
                          "whisper_language": "pt"})
    assert "Guardado" in r.text and calls[-1] == ("10.0.0.5", 10301, "pt")
    rt = app.state.runtime
    assert rt.get("whisper_host") == "10.0.0.5" and rt.get("whisper_port") == 10301
    assert rt.transcriber().host == "10.0.0.5"
    r = client.post("/settings/whisper", auth=login, headers=SAME,
                    data={"action": "save", "whisper_host": "x", "whisper_port": "abc"})
    assert "número" in r.text
    r = client.post("/settings/ollama", auth=login, headers=SAME,
                    data={"action": "test", "ollama_url": "http://10.0.0.5:11434", "ollama_model": "",
                          "ollama_num_ctx": "16384"})
    assert "<option >a:1</option>" in r.text or "<option>a:1</option>" in r.text.replace(" >", ">")
    client.post("/settings/ollama", auth=login, headers=SAME,
                data={"action": "save", "ollama_url": "http://10.0.0.5:11434", "ollama_model": "b:2",
                      "ollama_num_ctx": "16384"})
    assert rt.summarizer().model == "b:2"
    assert app.state.worker.stages == ("queued", "transcribed")
    r = client.post("/settings/general", auth=login, headers=SAME, data={"timezone": "America/Sao_Paulo"})
    assert rt.timezone == "America/Sao_Paulo"
    r = client.post("/settings/general", auth=login, headers=SAME, data={"timezone": "Marte/Olympus"})
    assert "desconhecido" in r.text and rt.timezone == "America/Sao_Paulo"


def test_environment_is_only_the_initial_value(tmp_path, monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WHISPER_HOST", "from-env")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "env-password")
    app = create_app(Settings(), start_worker=False)
    client, rt = TestClient(app, headers={"Accept-Language": "pt-PT"}), app.state.runtime
    monkeypatch.setenv("OLLAMA_URL", "http://ollama-env:11434")
    assert rt.setup_code is None and rt.from_env("whisper_host") and rt.get("whisper_host") == "from-env"
    page = client.get("/settings", auth=("x", "env-password")).text
    assert "Valor inicial do .env (WHISPER_HOST)" in page and "DASHBOARD_PASSWORD no .env" in page
    assert "' disabled" not in page and "name=whisper_host value='from-env' " in page
    # the page wins over .env, also with an empty value (summaries switched off)
    assert rt.update({"whisper_host": "other"}) == ["whisper_host"] and rt.get("whisper_host") == "other"
    assert not rt.from_env("whisper_host")
    assert rt.update({"ollama_url": ""}) == ["ollama_url"] and rt.get("ollama_url") == ""
    # saving the same value as .env pins it without counting as a change
    assert rt.update({"whisper_port": "10300"}) == [] and rt.db.config_get("whisper_port") == "10300"
    assert "Valor inicial do .env (WHISPER_HOST)" not in client.get("/settings", auth=("x", "env-password")).text


def test_time_zone_for_the_device(fresh):
    client, app = fresh
    assert client.get("/api/v1/status", headers=bearer(app)).json()["tz"] == "WET0WEST,M3.5.0/1,M10.5.0"
    app.state.runtime.update({"timezone": "America/Sao_Paulo"})
    assert client.get("/api/v1/status", headers=bearer(app)).json()["tz"] == "<-03>3"
    app.state.runtime.update({"timezone": "Europe/Berlin"})
    assert client.get("/api/v1/status", headers=bearer(app)).json()["tz"] == "CET-1CEST,M3.5.0,M10.5.0/3"


def test_rotate_token(fresh):
    client, app = fresh
    login = setup(client, app)
    old = bearer(app)
    assert client.get("/api/v1/status", headers=old).status_code == 200
    r = client.post("/settings/token", auth=login, headers=SAME)
    assert "Token novo" in r.text
    assert client.get("/api/v1/status", headers=old).status_code == 401
    assert client.get("/api/v1/status", headers=bearer(app)).status_code == 200


def test_change_password(fresh):
    client, app = fresh
    login = setup(client, app)
    r = client.post("/settings/password", auth=login, headers=SAME,
                    data={"old": "errada", "pw1": "nova-password", "pw2": "nova-password"})
    assert "atual está errada" in r.text
    r = client.post("/settings/password", auth=login, headers=SAME,
                    data={"old": login[1], "pw1": "nova-password", "pw2": "nova-password"})
    assert "Password mudada" in r.text
    assert client.get("/settings", auth=("x", "nova-password")).status_code == 200
    assert client.get("/settings", auth=login).status_code == 401


def test_device_report_is_shown(fresh):
    client, app = fresh
    login = setup(client, app)
    r = client.get("/api/v1/status", headers={**bearer(app), "X-Device-Id": "gravador-abc123",
                                               "X-Firmware": "0.7.0", "X-Battery-Mv": "3900",
                                               "X-Rssi": "-60", "X-Pending": "2"})
    assert r.json()["firmware"] is None
    page = client.get("/settings", auth=login).text
    assert "gravador-abc123" in page and "0.7.0" in page and "-60 dBm" in page and "80 %" in page


def fake_image(version="0.7.0", project="gravador", size=4096) -> bytes:
    b = bytearray(size)
    b[0] = firmware.IMAGE_MAGIC
    struct.pack_into("<I", b, firmware.APP_DESC_OFFSET, firmware.APP_DESC_MAGIC)
    for off, text in ((16, version), (48, project), (80, "12:00:00"), (96, "Dec 16 2026"), (112, "v5.5.1")):
        b[firmware.APP_DESC_OFFSET + off:firmware.APP_DESC_OFFSET + off + len(text)] = text.encode()
    return bytes(b)


def test_firmware_publish_and_download(fresh):
    client, app = fresh
    login = setup(client, app)
    img = fake_image()
    r = client.post("/settings/firmware", auth=login, headers=SAME,
                    files={"file": ("gravador.bin", img, "application/octet-stream")})
    assert "Firmware 0.7.0 publicado" in r.text
    st = client.get("/api/v1/status", headers=bearer(app)).json()
    assert st["firmware"] == {"version": "0.7.0", "size": len(img), "sha256": hashlib.sha256(img).hexdigest()}
    d = client.get("/api/v1/firmware", headers=bearer(app))
    assert d.status_code == 200 and d.content == img and d.headers["x-firmware-version"] == "0.7.0"
    assert client.get("/api/v1/firmware").status_code == 401
    # a newer image replaces the old file
    client.post("/settings/firmware", auth=login, headers=SAME,
                files={"file": ("gravador.bin", fake_image("0.7.1"), "application/octet-stream")})
    files = sorted(p.name for p in app.state.settings.firmware_dir.iterdir())
    assert files == ["gravador-0.7.1.bin"]
    client.post("/settings/firmware/remove", auth=login, headers=SAME)
    assert client.get("/api/v1/firmware", headers=bearer(app)).status_code == 404


@pytest.mark.parametrize("img,msg", [
    (b"\x00" * 4096, "não é uma imagem"),
    (fake_image(project="outro"), "outro projeto"),
    (fake_image(version="1 2"), "versão inválida"),
])
def test_firmware_refuses_bad_images(fresh, img, msg):
    client, app = fresh
    login = setup(client, app)
    r = client.post("/settings/firmware", auth=login, headers=SAME,
                    files={"file": ("x.bin", img, "application/octet-stream")})
    assert msg in r.text and firmware.current(app.state.db) is None


def test_real_firmware_image_if_built():
    p = pathlib.Path(__file__).parent.parent.parent / "firmware" / "build" / "gravador.bin"
    if not p.exists():
        pytest.skip("firmware not built")
    assert firmware.parse(p.read_bytes())["project"] == "gravador"


def test_languages(fresh):
    client, app = fresh
    rt = app.state.runtime
    rt.set_password("12345678")
    en = TestClient(app, headers={"Accept-Language": "en-GB,en;q=0.9"})
    auth = ("x", "12345678")
    assert "Settings" in en.get("/settings", auth=auth).text
    assert "Definições" in client.get("/settings", auth=auth).text  # pt-PT browser
    assert "lang=pt-PT" in client.get("/", auth=auth).text
    # fixed language for everyone, from the settings page
    r = client.post("/settings/general", auth=auth, headers={"Origin": "http://testserver"},
                    data={"ui_language": "en", "device_language": "pt", "summary_language": "en"})
    assert "Saved." in r.text and "lang=en" in r.text
    assert (rt.device_lang, rt.summary_lang) == ("pt", "en")
    assert client.get("/api/v1/status", headers=bearer(app)).json()["lang"] == "pt"
    r = client.post("/settings/general", auth=auth, headers={"Origin": "http://testserver"},
                    data={"ui_language": "xx"})
    assert "Unknown language." in r.text and rt.get("ui_language") == "en"
    # defaults: summaries follow the spoken language; recorders keep their own
    rt.update({"summary_language": "", "device_language": "", "whisper_language": "pt"})
    assert rt.summary_lang == "pt" and rt.device_lang == ""
    assert "lang" not in client.get("/api/v1/status", headers=bearer(app)).json()
