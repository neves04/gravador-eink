import hashlib
import importlib.util
import json
import pathlib
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.worker import Worker

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}

_sim = importlib.util.spec_from_file_location(
    "sim", pathlib.Path(__file__).parent.parent / "tools" / "simulate_device.py")
sim = importlib.util.module_from_spec(_sim)
_sim.loader.exec_module(sim)


class FakeTranscriber:
    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def transcribe(self, path):
        self.calls.append(path)
        if self.fail:
            self.fail -= 1
            raise RuntimeError("model crashed")
        return "olá, isto é um teste"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    monkeypatch.setenv("WHISPER_HOST", "whisper.invalid")
    fake = FakeTranscriber()
    app = create_app(Settings(), fake, start_worker=False)
    return TestClient(app, headers={"Accept-Language": "pt-PT"}), app, fake, tmp_path


def put(client, rec_id, data, sha=None, **headers):
    h = {**AUTH, "X-Content-SHA256": sha or hashlib.sha256(data).hexdigest(), **headers}
    return client.put(f"/api/v1/recordings/{rec_id}", content=data, headers=h)


def test_refuses_to_start_without_token(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", "short")
    with pytest.raises(SystemExit):
        create_app(Settings(), FakeTranscriber())


def test_upload_confirms_with_checksum(env):
    client, app, _, tmp = env
    wav = sim.make_wav(1.5)
    r = put(client, "20261215-172929-0002", wav, **{"X-Recorded-At": "1797355769"})
    assert r.status_code == 201
    body = r.json()
    assert body["sha256"] == hashlib.sha256(wav).hexdigest()
    assert body["bytes"] == len(wav) and body["duration_s"] == 1.5 and body["status"] == "queued"
    assert (tmp / "audio" / "20261215-172929-0002.wav").read_bytes() == wav
    assert not list((tmp / "incoming").iterdir())


def test_requires_token(env):
    client, *_ = env
    wav = sim.make_wav(0.1)
    r = client.put("/api/v1/recordings/x1", content=wav,
                   headers={"X-Content-SHA256": hashlib.sha256(wav).hexdigest()})
    assert r.status_code == 401
    assert client.get("/api/v1/recordings", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_checksum_mismatch_is_rejected_and_not_stored(env):
    client, app, _, tmp = env
    r = put(client, "bad1", sim.make_wav(0.5), sha="0" * 64)
    assert r.status_code == 422
    assert app.state.db.get("bad1") is None
    assert not (tmp / "audio" / "bad1.wav").exists()


def test_retry_after_lost_confirmation_is_idempotent(env):
    client, app, *_ = env
    wav = sim.make_wav(0.5)
    assert put(client, "dup1", wav).status_code == 201
    r = put(client, "dup1", wav)
    assert r.status_code == 200 and r.json()["duplicate"] is True
    assert len(app.state.db.list()) == 1


def test_same_id_different_audio_conflicts(env):
    client, app, *_ = env
    assert put(client, "c1", sim.make_wav(0.5)).status_code == 201
    assert put(client, "c1", sim.make_wav(0.7)).status_code == 409
    assert app.state.db.get("c1")["duration_s"] == 0.5


def test_rejects_non_wav_and_bad_ids(env):
    client, *_ = env
    assert put(client, "n1", b"not a wav at all").status_code == 415
    assert put(client, "..%2Fetc", sim.make_wav(0.1)).status_code in (400, 404)
    assert put(client, "-x", sim.make_wav(0.1)).status_code == 400


def test_worker_transcribes_and_retries_with_backoff(env):
    client, app, fake, _ = env
    put(client, "w1", sim.make_wav(0.5))
    worker: Worker = app.state.worker
    fake.fail = 1
    assert worker.run_once()  # server down: back to the queue, not due yet
    rec = app.state.db.get("w1")
    assert rec["status"] == "queued" and "model crashed" in rec["error"]
    assert rec["next_attempt_at"] > time.time() + 30
    assert not worker.run_once()  # waiting for the backoff
    app.state.db.update("w1", next_attempt_at=0)
    assert worker.run_once()
    rec = client.get("/api/v1/recordings/w1", headers=AUTH).json()
    assert rec["status"] == "transcribed" and rec["transcript"] == "olá, isto é um teste"
    assert rec["error"] is None
    assert not worker.run_once()


def test_never_gives_up_on_transient_errors(env):
    client, app, fake, _ = env
    put(client, "e1", sim.make_wav(0.2))
    fake.fail = 99
    for _ in range(10):
        app.state.db.update("e1", next_attempt_at=0)
        app.state.worker.run_once()
    rec = app.state.db.get("e1")
    assert rec["status"] == "queued" and rec["attempts"] == 10
    assert rec["next_attempt_at"] - time.time() > 3000  # capped at one hour


def test_unsupported_audio_is_a_permanent_error(env):
    client, app, *_ = env
    from app.whisper_client import WhisperClient
    app.state.runtime._fixed_t = WhisperClient("127.0.0.1", 9, "pt")  # never reached
    put(client, "f1", sim.make_wav(0.2, rate=8000))
    app.state.worker.run_once()
    rec = app.state.db.get("f1")
    assert rec["status"] == "error" and "unsupported WAV format" in rec["error"]


def test_interrupted_transcription_is_requeued_on_restart(env, tmp_path):
    client, app, *_ = env
    put(client, "r1", sim.make_wav(0.2))
    app.state.db.claim_next()  # simulate a crash while transcribing
    assert app.state.db.get("r1")["status"] == "transcribing"
    app2 = create_app(Settings(), FakeTranscriber(), start_worker=False)
    assert app2.state.db.requeue_interrupted() == 1
    assert app2.state.db.get("r1")["status"] == "queued"


@pytest.fixture
def live(tmp_path, monkeypatch):
    """Real uvicorn server, so real network streaming and disconnects are exercised."""
    import socket
    import threading
    import uvicorn
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    monkeypatch.setenv("WHISPER_HOST", "whisper.invalid")
    app = create_app(Settings(), FakeTranscriber(), start_worker=False)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}", app, tmp_path
    server.should_exit = True
    t.join(5)


def test_dropped_connection_stores_nothing_then_retry_succeeds(live):
    url, app, tmp = live
    wav = sim.make_wav(2)
    sha = hashlib.sha256(wav).hexdigest()
    status, msg = sim.upload(url, TOKEN, "drop1", wav, sha, 0, drop_at=20000)
    assert status is None
    time.sleep(0.3)
    assert app.state.db.get("drop1") is None
    assert not list((tmp / "incoming").iterdir())
    status, body = sim.upload(url, TOKEN, "drop1", wav, sha, 0)
    assert status == 201 and json.loads(body)["sha256"] == sha


def test_streamed_upload_of_a_long_recording(live):
    url, app, tmp = live
    wav = sim.make_wav(1) * 1 + b"\0" * (16000 * 2 * 600)  # ~10 min of audio, ~19 MB
    sha = hashlib.sha256(wav).hexdigest()
    status, body = sim.upload(url, TOKEN, "long1", wav, sha, 0)
    assert status == 201
    assert (tmp / "audio" / "long1.wav").stat().st_size == len(wav)


def test_dashboard_requires_auth(env):
    client, *_ = env
    assert client.get("/").status_code == 401
    put(client, "d1", sim.make_wav(0.2))
    r = client.get("/", auth=("x", TOKEN))
    assert r.status_code == 200 and "d1" in r.text


def test_audio_download(env):
    client, *_ = env
    wav = sim.make_wav(0.3)
    put(client, "a1", wav)
    r = client.get("/api/v1/recordings/a1/audio", headers=AUTH)
    assert r.status_code == 200 and r.content == wav


def test_retry_now_skips_the_backoff(env):
    client, app, fake, _ = env
    put(client, "q1", sim.make_wav(0.2))
    fake.fail = 1
    app.state.worker.run_once()
    assert not app.state.worker.run_once()
    r = client.post("/api/v1/recordings/q1/retry", headers=AUTH)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert app.state.worker.run_once()
    assert app.state.db.get("q1")["status"] == "transcribed"
