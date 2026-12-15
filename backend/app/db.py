"""SQLite persistence. One connection per call; WAL so the worker and the API
can run concurrently."""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id              TEXT PRIMARY KEY,       -- device ID, e.g. 20261215-172929-0002
    device_id       TEXT NOT NULL DEFAULT '',
    sha256          TEXT NOT NULL,
    bytes           INTEGER NOT NULL,
    duration_s      REAL,
    recorded_at     INTEGER,                -- UTC epoch from the device, NULL if unknown
    received_at     INTEGER NOT NULL,
    -- queued -> transcribing -> transcribed (phase 6 adds enrichment states);
    -- error is only for problems a retry cannot fix (e.g. unsupported audio).
    status          TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    error           TEXT,                   -- last error, kept while retrying
    transcript      TEXT,
    transcribed_at  INTEGER
);
CREATE INDEX IF NOT EXISTS recordings_status ON recordings(status, next_attempt_at);
"""

class DB:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def get(self, rec_id: str):
        with self.conn() as c:
            r = c.execute("SELECT * FROM recordings WHERE id = ?", (rec_id,)).fetchone()
        return dict(r) if r else None

    def insert(self, rec: dict):
        cols = ", ".join(rec)
        marks = ", ".join("?" for _ in rec)
        with self.conn() as c:
            c.execute(f"INSERT INTO recordings ({cols}) VALUES ({marks})", tuple(rec.values()))

    def list(self, limit: int = 100, offset: int = 0):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM recordings ORDER BY COALESCE(recorded_at, received_at) DESC, id DESC "
                "LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [dict(r) for r in rows]

    def claim_next(self):
        """Atomically takes the oldest queued recording and marks it transcribing."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute("SELECT id FROM recordings WHERE status = 'queued' AND next_attempt_at <= ? "
                          "ORDER BY received_at, id LIMIT 1", (now(),)).fetchone()
            if not r:
                return None
            c.execute("UPDATE recordings SET status = 'transcribing', attempts = attempts + 1 "
                      "WHERE id = ?", (r["id"],))
            row = c.execute("SELECT * FROM recordings WHERE id = ?", (r["id"],)).fetchone()
        return dict(row)

    def update(self, rec_id: str, **fields):
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE recordings SET {sets} WHERE id = ?", (*fields.values(), rec_id))

    def requeue_interrupted(self) -> int:
        """Recordings left 'transcribing' by a crash/restart go back to the queue."""
        with self.conn() as c:
            return c.execute("UPDATE recordings SET status = 'queued' WHERE status = 'transcribing'").rowcount

    def next_due(self) -> int | None:
        """Earliest next_attempt_at among queued recordings, or None."""
        with self.conn() as c:
            r = c.execute("SELECT MIN(next_attempt_at) t FROM recordings WHERE status = 'queued'").fetchone()
        return r["t"]

    def counts(self) -> dict:
        with self.conn() as c:
            rows = c.execute("SELECT status, COUNT(*) n FROM recordings GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}


def now() -> int:
    return int(time.time())
