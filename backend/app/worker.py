"""Background queue. One worker thread, one note at a time (the Whisper/Ollama GPU
is shared with other services). A failed note goes back to the queue with an
increasing delay and is never dropped, except for errors a retry cannot fix."""
import logging
import threading
from typing import Protocol

from .config import Settings
from .db import DB, now
from .whisper_client import AudioFormatError

log = logging.getLogger("worker")
BACKOFF_S = (60, 120, 300, 900, 1800, 3600)  # then hourly


class Transcriber(Protocol):
    def transcribe(self, wav_path: str) -> str: ...


def backoff(attempts: int) -> int:
    return BACKOFF_S[min(attempts, len(BACKOFF_S)) - 1] if attempts > 0 else 0


class Worker:
    def __init__(self, db: DB, s: Settings, transcriber: Transcriber):
        self.db, self.s, self.t = db, s, transcriber
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)

    def start(self):
        n = self.db.requeue_interrupted()
        if n:
            log.warning("requeued %d recording(s) interrupted by a restart", n)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=5)

    def notify(self):
        self._wake.set()

    def run_once(self) -> bool:
        """Processes one due recording. Returns False if nothing was due."""
        rec = self.db.claim_next()
        if not rec:
            return False
        path = self.s.audio_dir / f"{rec['id']}.wav"
        log.info("transcribing %s (%.0f s, attempt %d)", rec["id"], rec["duration_s"] or 0, rec["attempts"])
        try:
            text = self.t.transcribe(str(path))
        except (AudioFormatError, FileNotFoundError) as e:
            log.error("cannot transcribe %s: %s", rec["id"], e)
            self.db.update(rec["id"], status="error", error=f"{type(e).__name__}: {e}"[:500])
            return True
        except Exception as e:  # noqa: BLE001 - server down, timeout, ...: try again later
            delay = backoff(rec["attempts"])
            log.warning("transcription of %s failed (%s: %s); retrying in %d s",
                        rec["id"], type(e).__name__, e, delay)
            self.db.update(rec["id"], status="queued", next_attempt_at=now() + delay,
                           error=f"{type(e).__name__}: {e}"[:500])
            return True
        # Stored before any later step (Ollama, phase 6), so a note is never transcribed twice.
        self.db.update(rec["id"], status="transcribed", transcript=text, error=None, transcribed_at=now())
        log.info("transcribed %s: %d characters", rec["id"], len(text))
        return True

    def _run(self):
        while not self._stop.is_set():
            if self.run_once():
                continue
            due = self.db.next_due()
            wait = 300 if due is None else max(1, min(300, due - now()))
            self._wake.wait(timeout=wait)
            self._wake.clear()
