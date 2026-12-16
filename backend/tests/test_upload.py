"""Notes from audio and video files uploaded on the dashboard (needs ffmpeg)."""
import shutil
import subprocess
import wave

import pytest
from fastapi.testclient import TestClient

from app import media
from app.config import Settings
from app.main import create_app
from app.worker import note_context

pytestmark = pytest.mark.skipif(not media.available(), reason="ffmpeg is not installed")
SAME = {"Origin": "http://testserver"}
AUTH = ("eu", "segredo-do-painel")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=3", "-f", "lavfi", "-i", "color=c=blue:s=160x120:d=3",
           "-shortest", "-c:v", "mpeg4", "-c:a", "aac", "-ac", "2", "-ar", "44100",
           "-metadata", "creation_time=2026-12-10T09:30:00Z", str(d / "meeting.mp4"))
    ffmpeg("-f", "lavfi", "-i", "sine=d=2", "-c:a", "libopus", str(d / "voice.ogg"))
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-c:v", "mpeg4", str(d / "mute.mp4"))
    (d / "list.m3u8").write_text("#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n")
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", "t" * 32)
    monkeypatch.setenv("DASHBOARD_PASSWORD", AUTH[1])
    monkeypatch.setenv("MAX_MEDIA_UPLOAD_MB", "1")
    app = create_app(Settings(), start_worker=False)
    client = TestClient(app, headers={"Accept-Language": "pt-PT"})
    client.auth = AUTH
    return client, app, tmp_path


def post(client, path, name, mtime=None, headers=SAME):
    q = {"name": name} | ({"mtime": mtime} if mtime else {})
    return client.post("/upload", params=q, content=path.read_bytes(), headers=headers)


def test_page_is_listed_and_translated(env):
    client, _app, _ = env
    r = client.get("/upload")
    assert r.status_code == 200 and "Carregar um ficheiro" in r.text and 'href="/upload"' in r.text
    assert TestClient(env[1]).get("/upload").status_code == 401


def test_video_becomes_a_queued_note(env, files):
    client, app, data = env
    r = post(client, files / "meeting.mp4", "Reunião cliente.mp4")
    assert r.status_code == 200, r.text
    rec_id = r.json()["id"]
    rec = app.state.db.get(rec_id)
    assert rec["status"] == "queued" and rec["device_id"] == "upload"
    assert rec["source_name"] == "Reunião cliente.mp4"
    assert rec["recorded_at"] == 1796895000  # from the file's creation_time
    assert 2.9 <= rec["duration_s"] <= 3.1
    with wave.open(str(data / "audio" / f"{rec_id}.wav")) as w:  # the recorder's format
        assert (w.getframerate(), w.getsampwidth(), w.getnchannels()) == (16000, 2, 1)
    assert not list((data / "incoming").iterdir())  # the original is not kept
    page = client.get(f"/notes/{rec_id}").text
    assert "Reunião cliente.mp4" in page
    assert '"Reunião cliente.mp4"' in note_context(rec, "Europe/Lisbon", "en")


def test_audio_file_uses_the_browser_date(env, files):
    client, app, _ = env
    r = post(client, files / "voice.ogg", "voice.ogg", mtime=1765000000000)
    assert r.status_code == 200, r.text
    assert app.state.db.get(r.json()["id"])["recorded_at"] == 1765000000


def test_same_file_twice_points_to_the_first_note(env, files):
    client, _app, _ = env
    first = post(client, files / "voice.ogg", "a.ogg").json()
    again = post(client, files / "voice.ogg", "b.ogg").json()
    assert again == {**first, "duplicate": True}


def test_refuses_files_without_sound_or_unsafe_formats(env, files):
    client, app, data = env
    r = post(client, files / "mute.mp4", "mute.mp4")
    assert r.status_code == 422 and "não tem som" in r.json()["error"]
    r = post(client, files / "list.m3u8", "list.m3u8")
    assert r.status_code == 422 and "não é um áudio ou vídeo" in r.json()["error"]
    assert app.state.db.list() == [] and not list((data / "incoming").iterdir())


def test_size_limit_and_same_site(env, tmp_path):
    client, _app, data = env
    big = tmp_path / "big.mp3"
    big.write_bytes(b"\0" * (1024 * 1024 + 1))
    r = post(client, big, "big.mp3")
    assert r.status_code == 413 and "1 MB" in r.json()["error"]
    assert post(client, big, "big.mp3", headers={"Origin": "http://evil.example"}).status_code == 403
    assert not list((data / "incoming").iterdir())


def test_file_names_are_cleaned():
    from app.uploads import clean_name
    assert clean_name("../../etc/passwd") == "passwd"
    assert clean_name("C:\\Users\\x\\call\x00.m4a") == "call.m4a"
    assert clean_name("") == "file"


def test_without_ffmpeg_the_page_says_so(env, monkeypatch, files):
    client, _app, _ = env
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    assert "não está instalado" in client.get("/upload").text
    assert post(client, files / "voice.ogg", "v.ogg").status_code == 503
