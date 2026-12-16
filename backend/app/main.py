"""HTTP API. The device uploads each recording with PUT and deletes its local copy
only after the response confirms the same SHA-256 it computed itself."""
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from . import wav
from .config import Settings
from .dashboard import make_router
from .db import DB, now
from . import firmware
from .ops import Busy, NoteOps
from .runtime import Runtime
from .settings_page import make_settings_router
from .uploads import make_upload_router
from .worker import Summarizer, Transcriber, Worker

log = logging.getLogger("api")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def public(rec: dict, full: bool = False) -> dict:
    keys = ("id", "device_id", "sha256", "bytes", "duration_s", "recorded_at", "received_at",
            "status", "attempts", "next_attempt_at", "error", "transcribed_at",
            "title", "kind", "summarized_at")
    out = {k: rec.get(k) for k in keys}
    out["note"] = json.loads(rec["note_json"]) if rec.get("note_json") else None
    if full or rec["transcript"] is None or len(rec["transcript"]) <= 300:
        out["transcript"] = rec["transcript"]
    else:
        out["transcript"] = rec["transcript"][:300] + "…"
    return out


_NO_LLM = object()


def create_app(settings: Settings | None = None, transcriber: Transcriber | None = None,
               start_worker: bool = True, summarizer: Summarizer | None | object = _NO_LLM) -> FastAPI:
    s = settings or Settings()
    s.audio_dir.mkdir(parents=True, exist_ok=True)
    incoming = s.data_dir / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    for stale in incoming.glob("*.part"):  # uploads cut off by a restart
        stale.unlink(missing_ok=True)
    s.notes_dir.mkdir(parents=True, exist_ok=True)
    s.firmware_dir.mkdir(parents=True, exist_ok=True)
    db = DB(s.db_path)
    # Injected clients (tests) are used as they are; otherwise they follow the settings.
    rt = Runtime(db, s, transcriber, None if summarizer is _NO_LLM else summarizer,
                 inject_summarizer=summarizer is not _NO_LLM)
    if not rt.transcriber():
        log.warning("Whisper is not configured: notes are stored but wait to be transcribed "
                    "(set it on the settings page)")
    if not rt.summarizer():
        log.warning("Ollama is not configured: notes are transcribed but not summarised")
    worker = Worker(db, s, rt)
    ops = NoteOps(db, s, worker)
    finalize_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.start()
        yield
        if start_worker:
            worker.stop()

    app = FastAPI(title="gravador-eink backend", version="0.7.0", lifespan=lifespan)
    app.state.db, app.state.worker, app.state.settings, app.state.runtime = db, worker, s, rt
    app.include_router(make_settings_router(db, s, rt, worker))
    app.include_router(make_router(db, s, rt, worker, ops))
    app.include_router(make_upload_router(db, s, rt, worker))

    def check_token(authorization: str | None):
        expected = f"Bearer {rt.device_token}"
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
    def retry(rec_id: str, stage: str = "transcript", authorization: str | None = Header(None)):
        """Runs a stage again now: stage=transcript (default) or stage=summary."""
        check_token(authorization)
        if stage not in ("transcript", "summary"):
            raise HTTPException(400, "stage must be transcript or summary")
        try:
            rec = ops.redo(rec_id, stage)
        except Busy:
            raise HTTPException(409, "being processed right now")
        if not rec:
            raise HTTPException(404, "not found")
        return public(rec)

    @app.delete("/api/v1/recordings/{rec_id}", status_code=204)
    def delete_recording(rec_id: str, authorization: str | None = Header(None)):
        check_token(authorization)
        try:
            if not ops.delete(rec_id):
                raise HTTPException(404, "not found")
        except Busy:
            raise HTTPException(409, "being processed right now")

    @app.get("/api/v1/tasks")
    def list_tasks(open: bool = True, limit: int = 50, authorization: str | None = Header(None)):
        """Tasks from the summaries, newest notes first (the device shows the open ones)."""
        check_token(authorization)
        keys = ("id", "rec_id", "text", "owner", "due", "title")
        return [{k: t[k] for k in keys} | {"done": bool(t["done"]), "owner_inferred": bool(t["owner_inferred"])}
                for t in db.tasks(open_only=open, limit=min(max(limit, 1), 500))]

    @app.post("/api/v1/tasks/{task_id}/done")
    def task_done(task_id: int, done: bool = True, authorization: str | None = Header(None)):
        check_token(authorization)
        with db.conn() as c:
            t = c.execute("SELECT rec_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not t:
            raise HTTPException(404, "not found")
        db.set_task_done(task_id, done)
        worker.export(t["rec_id"])
        return {"id": task_id, "done": done}

    @app.get("/api/v1/status")
    def status(request: Request, authorization: str | None = Header(None),
               x_device_id: str | None = Header(None), x_firmware: str | None = Header(None),
               x_battery_mv: int | None = Header(None), x_rssi: int | None = Header(None),
               x_pending: int | None = Header(None)):
        check_token(authorization)
        if x_device_id:  # each sync starts here: remember the device's last report
            db.device_seen(x_device_id[:64], firmware=(x_firmware or "")[:32] or None,
                           battery_mv=x_battery_mv, rssi=x_rssi, pending=x_pending,
                           ip=request.client.host if request.client else None)
        fw = firmware.current(db)
        out = {"counts": db.counts(), "time": now(), "tz": rt.timezone_posix,
                "open_tasks": len(db.tasks(limit=1000)),
                "firmware": {"version": fw["version"], "size": fw["size"], "sha256": fw["sha256"]}
                if fw else None}
        if rt.device_lang:  # otherwise each recorder keeps the language chosen on it
            out["lang"] = rt.device_lang
        return out

    @app.get("/api/v1/firmware")
    def firmware_download(authorization: str | None = Header(None)):
        """The firmware image published on the settings page (for OTA updates)."""
        check_token(authorization)
        fw = firmware.current(db)
        if not fw:
            raise HTTPException(404, "no firmware published")
        return FileResponse(s.firmware_dir / fw["file"], media_type="application/octet-stream",
                            headers={"X-Firmware-Version": fw["version"], "X-Content-SHA256": fw["sha256"]})

    return app
