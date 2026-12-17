"""Note operations shared by the JSON API and the dashboard."""
import logging

from . import markdown
from .db import DB

log = logging.getLogger("ops")


class Busy(Exception):
    """The note is being transcribed or summarised right now."""


class NoteOps:
    def __init__(self, db: DB, s, worker):
        self.db, self.s, self.worker = db, s, worker

    def redo(self, rec_id: str, stage: str) -> dict | None:
        """stage "transcript": transcribe again (and then summarise);
        stage "summary": summarise the stored transcript again."""
        rec = self.db.get(rec_id)
        if not rec:
            return None
        if rec["status"] in ("transcribing", "summarizing"):
            raise Busy()
        if stage == "summary" and rec.get("transcript") is not None and self.worker.rt.summarizer():
            self.db.update(rec_id, status="transcribed", attempts=0, next_attempt_at=0, error=None)
        else:
            self.db.update(rec_id, status="queued", attempts=0, next_attempt_at=0, error=None)
        self.worker.notify()
        return self.db.get(rec_id)

    def delete(self, rec_id: str) -> bool:
        rec = self.db.get(rec_id)
        if not rec:
            return False
        if rec["status"] in ("transcribing", "summarizing"):
            raise Busy()
        self.db.delete(rec_id)  # tasks go with it (ON DELETE CASCADE)
        (self.s.audio_dir / f"{rec_id}.wav").unlink(missing_ok=True)
        markdown.remove(self.s.notes_dir, rec.get("md_path"), rec.get("md_sha256"))
        log.info("deleted %s", rec_id)
        return True
