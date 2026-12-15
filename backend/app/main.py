"""HTTP API. The device uploads each recording with PUT and deletes its local copy
only after the response confirms the same SHA-256 it computed itself."""
import base64
import hashlib
import hmac
import html
import logging
import os
import re
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from . import wav
from .config import Settings
from .db import DB, now
from .whisper_client import WhisperClient
from .worker import Transcriber, Worker

log = logging.getLogger("api")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MIN_TOKEN_LEN = 16


def public(rec: dict, full: bool = False) -> dict:
    keys = ("id", "device_id", "sha256", "bytes", "duration_s", "recorded_at", "received_at",
            "status", "attempts", "next_attempt_at", "error", "transcribed_at")
    out = {k: rec[k] for k in keys}
    if full or rec["transcript"] is None or len(rec["transcript"]) <= 300:
        out["transcript"] = rec["transcript"]
    else:
        out["transcript"] = rec["transcript"][:300] + "…"
    return out


def create_app(settings: Settings | None = None, transcriber: Transcriber | None = None,
               start_worker: bool = True) -> FastAPI:
    s = settings or Settings()
    if len(s.device_token) < MIN_TOKEN_LEN:
        raise SystemExit(f"DEVICE_TOKEN must be set (at least {MIN_TOKEN_LEN} characters); "
                         "generate one with: openssl rand -hex 32")
    s.audio_dir.mkdir(parents=True, exist_ok=True)
    incoming = s.data_dir / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    for stale in incoming.glob("*.part"):  # uploads cut off by a restart
        stale.unlink(missing_ok=True)
    if transcriber is None:
        if not s.whisper_host:
            raise SystemExit("WHISPER_HOST must be set (the Wyoming Whisper server)")
        transcriber = WhisperClient(s.whisper_host, s.whisper_port, s.whisper_language,
                                    s.whisper_timeout_base_s, s.whisper_timeout_factor)
    db = DB(s.db_path)
    worker = Worker(db, s, transcriber)
    finalize_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.start()
        yield
        if start_worker:
            worker.stop()

    app = FastAPI(title="gravador-eink backend", version="0.4.0", lifespan=lifespan)
    app.state.db, app.state.worker, app.state.settings = db, worker, s

    def check_token(authorization: str | None):
        expected = f"Bearer {s.device_token}"
        if not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(401, "invalid or missing token")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.put("/api/v1/recordings/{rec_id}", status_code=201)
    async def upload(rec_id: str, request: Request,
                     authorization: str | None = Header(None),
                     x_content_sha256: str | None = Header(None),
                     x_recorded_at: int | None = Header(None),
                     x_device_id: str | None = Header(None),
                     content_length: int | None = Header(None)):
        check_token(authorization)
        if not ID_RE.match(rec_id):
            raise HTTPException(400, "invalid recording id")
        sha_claimed = (x_content_sha256 or "").lower()
        if not SHA_RE.match(sha_claimed):
            raise HTTPException(400, "X-Content-SHA256 header (64 hex chars) is required")
        if content_length is not None and content_length > s.max_upload_bytes:
            raise HTTPException(413, "recording too large")

        # The body is always read and verified, even for an id that already exists:
        # a retry after a lost confirmation gets the same confirmation again
        # ("duplicate": true) without storing a second copy.
        tmp = incoming / f"{rec_id}.{uuid.uuid4().hex}.part"
        h, size = hashlib.sha256(), 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > s.max_upload_bytes:
                        raise HTTPException(413, "recording too large")
                    h.update(chunk)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            if content_length is not None and size != content_length:
                raise HTTPException(400, f"body truncated: got {size} of {content_length} bytes")
            digest = h.hexdigest()
            if digest != sha_claimed:
                raise HTTPException(422, f"checksum mismatch: received data has sha256 {digest}")
            dur = await run_in_threadpool(wav.duration_s, tmp)
            if dur is None:
                raise HTTPException(415, "body is not a PCM WAV file")

            def finalize():
                with finalize_lock:
                    again = db.get(rec_id)
                    if again:  # a concurrent upload of the same id won the race
                        return again, again["sha256"] == digest
                    os.replace(tmp, s.audio_dir / f"{rec_id}.wav")
                    db.insert({"id": rec_id, "device_id": (x_device_id or "")[:64], "sha256": digest,
                               "bytes": size, "duration_s": dur, "recorded_at": x_recorded_at or None,
                               "received_at": now(), "status": "queued"})
                    return db.get(rec_id), None
            rec, dup = await run_in_threadpool(finalize)
            if dup is False:
                raise HTTPException(409, "a different recording with this id already exists")
        finally:
            tmp.unlink(missing_ok=True)
        if dup:
            return JSONResponse(status_code=200, content={**public(rec), "duplicate": True})
        worker.notify()
        log.info("received %s: %d bytes, %.1f s", rec_id, size, dur)
        return public(rec)

    @app.get("/api/v1/recordings")
    def list_recordings(limit: int = 100, offset: int = 0, authorization: str | None = Header(None)):
        check_token(authorization)
        return [public(r) for r in db.list(min(max(limit, 1), 500), max(offset, 0))]

    @app.get("/api/v1/recordings/{rec_id}")
    def get_recording(rec_id: str, authorization: str | None = Header(None)):
        check_token(authorization)
        rec = db.get(rec_id)
        if not rec:
            raise HTTPException(404, "not found")
        return public(rec, full=True)

    @app.get("/api/v1/recordings/{rec_id}/audio")
    def get_audio(rec_id: str, authorization: str | None = Header(None)):
        check_token(authorization)
        if not ID_RE.match(rec_id) or not db.get(rec_id):
            raise HTTPException(404, "not found")
        return FileResponse(s.audio_dir / f"{rec_id}.wav", media_type="audio/wav")

    @app.post("/api/v1/recordings/{rec_id}/retry")
    def retry(rec_id: str, authorization: str | None = Header(None)):
        """Puts a recording back in the queue now (after an error, or to redo it)."""
        check_token(authorization)
        rec = db.get(rec_id)
        if not rec:
            raise HTTPException(404, "not found")
        if rec["status"] == "transcribing":
            raise HTTPException(409, "being transcribed right now")
        db.update(rec_id, status="queued", attempts=0, next_attempt_at=0, error=None)
        worker.notify()
        return public(db.get(rec_id))

    @app.get("/api/v1/status")
    def status(authorization: str | None = Header(None)):
        check_token(authorization)
        return {"counts": db.counts(), "time": now()}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(authorization: str | None = Header(None)):
        # Minimal read-only page until the full dashboard (phase 6). HTTP Basic auth:
        # any user name, the device token as password.
        ok = False
        if authorization and authorization.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(authorization[6:]).decode().partition(":")
                ok = hmac.compare_digest(pw.encode(), s.device_token.encode())
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return HTMLResponse("authentication required", status_code=401,
                                headers={"WWW-Authenticate": 'Basic realm="gravador"'})
        rows = []
        for r in db.list(200):
            when = datetime.fromtimestamp(r["recorded_at"] or r["received_at"], timezone.utc)
            rows.append(
                f"<tr><td>{when:%Y-%m-%d %H:%M}</td><td>{html.escape(r['id'])}</td>"
                f"<td>{(r['duration_s'] or 0):.0f} s</td><td>{html.escape(r['status'])}</td>"
                f"<td>{html.escape(r['transcript'] or r['error'] or '')}</td></tr>")
        return ("<!doctype html><meta charset=utf-8><title>gravador</title>"
                "<style>body{font:15px system-ui;margin:2em}td{padding:.4em;vertical-align:top;"
                "border-bottom:1px solid #ddd}</style><h1>Notas</h1><table>"
                "<tr><th>Hora (UTC)</th><th>ID</th><th>Duração</th><th>Estado</th><th>Transcrição</th></tr>"
                + "".join(rows) + "</table>")

    return app
