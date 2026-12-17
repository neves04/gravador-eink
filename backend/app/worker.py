"""Background queue. One worker thread, one note at a time (the Whisper/Ollama GPU
is shared with other services). Two stages:

    queued --Whisper--> transcribed --Ollama--> done

The transcript is stored before Ollama is called, so a note is never transcribed
twice. A failed stage goes back to its queue with an increasing delay and is never
dropped, except for errors a retry cannot fix."""
import json
import logging
import threading
from typing import Protocol

from . import markdown
from .config import Settings
from .db import DB, now
from .llm import InvalidAnswer, Note
from .whisper_client import AudioFormatError

log = logging.getLogger("worker")
BACKOFF_S = (60, 120, 300, 900, 1800, 3600)  # then hourly
MAX_INVALID_ANSWERS = 3  # summarising stops (status error) after this many bad answers
WEEKDAYS = {  # not %A: the container has no locales
    "pt": ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira",
           "sábado", "domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}


class Transcriber(Protocol):
    def transcribe(self, wav_path: str) -> str: ...


class Summarizer(Protocol):
    def summarize(self, transcript: str, context: str = "") -> Note: ...


def backoff(attempts: int) -> int:
    return BACKOFF_S[min(attempts, len(BACKOFF_S)) - 1] if attempts > 0 else 0


def note_context(rec: dict, tz: str, lang: str = "pt") -> str:
    """When and how long, so the model can resolve "tomorrow" or "on Friday"."""
    when = markdown.local_time(rec, tz)
    dur = round(rec.get("duration_s") or 0)
    name = rec.get("source_name")
    if lang == "pt":
        day = WEEKDAYS["pt"][when.weekday()]
        out = (f"Gravação de {day}, {when:%d/%m/%Y às %H:%M} ({dur // 60} min {dur % 60} s)."
               if rec.get("recorded_at") else f"Gravação com {dur // 60} min {dur % 60} s.")
        return out + (f" Som do ficheiro \"{name}\"." if name else "")
    day = WEEKDAYS["en"][when.weekday()]
    out = (f"Recorded on {day}, {when:%Y-%m-%d at %H:%M} ({dur // 60} min {dur % 60} s)."
           if rec.get("recorded_at") else f"Recording of {dur // 60} min {dur % 60} s.")
    return out + (f' Sound from the file "{name}".' if name else "")


class Worker:
    """rt (runtime.Runtime) provides the current Whisper and Ollama clients, so a change
    on the settings page applies to the next note without a restart."""

    def __init__(self, db: DB, s: Settings, rt):
        self.db, self.s, self.rt = db, s, rt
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

    def export(self, rec_id: str):
        """(Re)writes the Markdown file of a note. Never fails the pipeline."""
        rec = self.db.get(rec_id)
        if not rec:
            return
        try:
            done = {t["text"] for t in self.db.tasks(open_only=False, rec_id=rec_id) if t["done"]}
            out = markdown.write(self.s.notes_dir, rec, self.rt.timezone, done, self.rt.summary_lang)
            if out is None:
                log.info("markdown of %s was edited elsewhere (%s): left as it is", rec_id, rec["md_path"])
                return
            rel, sha = out
            if (rel, sha) != (rec.get("md_path"), rec.get("md_sha256")):
                self.db.update(rec_id, md_path=rel, md_sha256=sha)
        except Exception as e:  # noqa: BLE001
            log.error("markdown export of %s failed: %s", rec_id, e)

    def _retry_later(self, rec: dict, stage: str, e: Exception):
        delay = backoff(rec["attempts"])
        log.warning("%s of %s failed (%s: %s); retrying in %d s",
                    "transcription" if stage == "queued" else "summary",
                    rec["id"], type(e).__name__, e, delay)
        self.db.update(rec["id"], status=stage, next_attempt_at=now() + delay,
                       error=f"{type(e).__name__}: {e}"[:500])

    @property
    def stages(self) -> tuple[str, ...]:
        """Queues that can be worked on with the current settings."""
        return (("queued",) if self.rt.transcriber() else ()) + \
               (("transcribed",) if self.rt.summarizer() else ())

    def run_once(self) -> bool:
        """Processes one due stage of one recording. Returns False if nothing was due."""
        stages = self.stages
        if not stages:
            return False
        rec = self.db.claim_next(stages)
        if not rec:
            return False
        if rec["status"] == "transcribing":
            self._transcribe(rec, self.rt.transcriber())
        else:
            self._summarize(rec, self.rt.summarizer())
        return True

    def _transcribe(self, rec: dict, t: Transcriber):
        path = self.s.audio_dir / f"{rec['id']}.wav"
        log.info("transcribing %s (%.0f s, attempt %d)", rec["id"], rec["duration_s"] or 0, rec["attempts"])
        try:
            text = t.transcribe(str(path))
        except (AudioFormatError, FileNotFoundError) as e:
            log.error("cannot transcribe %s: %s", rec["id"], e)
            self.db.update(rec["id"], status="error", error=f"{type(e).__name__}: {e}"[:500])
            return
        except Exception as e:  # noqa: BLE001 - server down, timeout, ...: try again later
            self._retry_later(rec, "queued", e)
            return
        # Stored before Ollama is involved: a note is never transcribed twice.
        self.db.update(rec["id"], status="transcribed", transcript=text, error=None,
                       transcribed_at=now(), attempts=0, next_attempt_at=0)
        log.info("transcribed %s: %d characters", rec["id"], len(text))
        self.export(rec["id"])

    def _summarize(self, rec: dict, llm: Summarizer):
        log.info("summarising %s (%d characters, attempt %d)", rec["id"],
                 len(rec["transcript"] or ""), rec["attempts"])
        try:
            note = llm.summarize(rec["transcript"] or "",
                                 note_context(rec, self.rt.timezone, getattr(llm, "lang", "pt")))
        except InvalidAnswer as e:
            if rec["attempts"] >= MAX_INVALID_ANSWERS:
                log.error("giving up summarising %s: %s", rec["id"], e)
                self.db.update(rec["id"], status="error", error=f"InvalidAnswer: {e}"[:500])
                return
            self._retry_later(rec, "transcribed", e)
            return
        except Exception as e:  # noqa: BLE001 - Ollama down, timeout, ...
            self._retry_later(rec, "transcribed", e)
            return
        self.db.update(rec["id"], status="done", title=note.title, kind=note.kind,
                       note_json=note.model_dump_json(), summarized_at=now(), error=None,
                       attempts=0, next_attempt_at=0)
        self.db.replace_tasks(rec["id"], [t.model_dump() for t in note.tasks])
        log.info("summarised %s: %r, %d task(s)", rec["id"], note.title, len(note.tasks))
        self.export(rec["id"])

    def _run(self):
        while not self._stop.is_set():
            try:
                if self.run_once():
                    continue
            except Exception:  # noqa: BLE001 - e.g. database locked: keep the thread alive
                log.exception("worker error")
                self._wake.wait(timeout=30)
                continue
            stages = self.stages
            due = self.db.next_due(stages) if stages else None
            wait = 300 if due is None else max(1, min(300, due - now()))
            self._wake.wait(timeout=wait)
            self._wake.clear()


def note_of(rec: dict) -> dict | None:
    return json.loads(rec["note_json"]) if rec.get("note_json") else None
