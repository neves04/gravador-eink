"""SQLite persistence. One connection per call; WAL so the worker and the API
can run concurrently."""
from __future__ import annotations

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
    -- queued -> transcribing -> transcribed -> summarizing -> done
    -- (transcribed is final when no Ollama server is configured);
    -- error is only for problems a retry cannot fix (e.g. unsupported audio).
    status          TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    error           TEXT,                   -- last error, kept while retrying
    transcript      TEXT,
    transcribed_at  INTEGER
);
CREATE INDEX IF NOT EXISTS recordings_status ON recordings(status, next_attempt_at);
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    rec_id      TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    text        TEXT NOT NULL,
    owner       TEXT,
    owner_inferred INTEGER NOT NULL DEFAULT 1,
    due         TEXT,
    done        INTEGER NOT NULL DEFAULT 0,
    done_at     INTEGER
);
CREATE INDEX IF NOT EXISTS tasks_open ON tasks(done, rec_id);
-- Settings saved from the dashboard (see runtime.py) and other small server state.
CREATE TABLE IF NOT EXISTS config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Last report from each recorder (sent with every sync).
CREATE TABLE IF NOT EXISTS devices (
    id          TEXT PRIMARY KEY,
    last_seen   INTEGER NOT NULL,
    firmware    TEXT,
    battery_mv  INTEGER,
    rssi        INTEGER,
    pending     INTEGER,
    ip          TEXT
);
"""

# Columns added after the first release; created on start-up if missing.
MIGRATIONS = {
    "title": "TEXT",
    "kind": "TEXT",
    "note_json": "TEXT",       # the validated Ollama result (llm.Note)
    "summarized_at": "INTEGER",
    "md_path": "TEXT",         # Markdown export, relative to NOTES_DIR
    "source_name": "TEXT",     # file name, for notes uploaded on the dashboard
    "source_sha256": "TEXT",   # SHA-256 of that file, to spot the same file uploaded twice
    "md_sha256": "TEXT",       # SHA-256 of the Markdown last written: a file that no longer
                               # matches was edited elsewhere and is left alone
}
ACTIVE = {"queued": "transcribing", "transcribed": "summarizing"}

class DB:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            have = {r["name"] for r in c.execute("PRAGMA table_info(recordings)")}
            for col, typ in MIGRATIONS.items():
                if col not in have:
                    c.execute(f"ALTER TABLE recordings ADD COLUMN {col} {typ}")
            have = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
            if "owner_inferred" not in have:
                c.execute("ALTER TABLE tasks ADD COLUMN owner_inferred INTEGER NOT NULL DEFAULT 1")

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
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

    def by_source(self, sha256: str):
        with self.conn() as c:
            r = c.execute("SELECT * FROM recordings WHERE source_sha256 = ? LIMIT 1", (sha256,)).fetchone()
        return dict(r) if r else None

    def list(self, limit: int = 100, offset: int = 0, q: str = "", kind: str = "", tag: str = ""):
        where, args = [], []
        if q:
            like = f"%{q}%"
            where.append("(title LIKE ? OR transcript LIKE ? OR note_json LIKE ? OR id LIKE ? "
                         "OR source_name LIKE ?)")
            args += [like, like, like, like, like]
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if tag:
            where.append("note_json LIKE ?")
            args.append(f'%"{tag}"%')
        sql = "SELECT * FROM recordings" + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY COALESCE(recorded_at, received_at) DESC, id DESC LIMIT ? OFFSET ?"
        with self.conn() as c:
            rows = c.execute(sql, (*args, limit, offset)).fetchall()
        return [dict(r) for r in rows]

    def claim_next(self, stages: tuple[str, ...] = ("queued", "transcribed")):
        """Atomically takes the oldest due recording waiting for one of the given stages
        and marks it as being worked on (queued -> transcribing, transcribed -> summarizing)."""
        marks = ", ".join("?" for _ in stages)
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute(f"SELECT id, status FROM recordings WHERE status IN ({marks}) "
                          "AND next_attempt_at <= ? ORDER BY received_at, id LIMIT 1",
                          (*stages, now())).fetchone()
            if not r:
                return None
            c.execute("UPDATE recordings SET status = ?, attempts = attempts + 1 WHERE id = ?",
                      (ACTIVE[r["status"]], r["id"]))
            row = c.execute("SELECT * FROM recordings WHERE id = ?", (r["id"],)).fetchone()
        return dict(row)

    def update(self, rec_id: str, **fields):
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE recordings SET {sets} WHERE id = ?", (*fields.values(), rec_id))

    def delete(self, rec_id: str) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM recordings WHERE id = ?", (rec_id,)).rowcount > 0

    def requeue_interrupted(self) -> int:
        """Work left half-done by a crash/restart goes back to its queue."""
        with self.conn() as c:
            n = c.execute("UPDATE recordings SET status = 'queued' WHERE status = 'transcribing'").rowcount
            n += c.execute("UPDATE recordings SET status = 'transcribed' WHERE status = 'summarizing'").rowcount
        return n

    def next_due(self, stages: tuple[str, ...] = ("queued", "transcribed")) -> int | None:
        """Earliest next_attempt_at among recordings waiting for work, or None."""
        marks = ", ".join("?" for _ in stages)
        with self.conn() as c:
            r = c.execute(f"SELECT MIN(next_attempt_at) t FROM recordings WHERE status IN ({marks})",
                          stages).fetchone()
        return r["t"]

    # --- config and devices --------------------------------------------------------

    def config_get(self, key: str) -> str | None:
        with self.conn() as c:
            r = c.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None

    def config_set(self, key: str, value: str | None):
        with self.conn() as c:
            if value is None:
                c.execute("DELETE FROM config WHERE key = ?", (key,))
            else:
                c.execute("INSERT INTO config (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def device_seen(self, dev_id: str, **fields):
        cols = ["id", "last_seen", *fields]
        vals = [dev_id, now(), *fields.values()]
        sets = ", ".join(f"{k} = excluded.{k}" for k in cols[1:])
        with self.conn() as c:
            c.execute(f"INSERT INTO devices ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
                      f"ON CONFLICT(id) DO UPDATE SET {sets}", vals)

    def devices(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM devices ORDER BY last_seen DESC")]

    # --- tasks -------------------------------------------------------------------

    def replace_tasks(self, rec_id: str, tasks: list[dict]):
        """Stores the tasks of a note; a task already ticked off stays done when the
        note is summarised again and the same task (same text) comes back."""
        with self.conn() as c:
            done = {r["text"]: r["done_at"] for r in
                    c.execute("SELECT text, done_at FROM tasks WHERE rec_id = ? AND done = 1", (rec_id,))}
            c.execute("DELETE FROM tasks WHERE rec_id = ?", (rec_id,))
            for i, t in enumerate(tasks):
                c.execute("INSERT INTO tasks (rec_id, idx, text, owner, owner_inferred, due, done, done_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (rec_id, i, t["text"], t.get("owner"), int(t.get("owner_inferred", True)), t.get("due"),
                           int(t["text"] in done), done.get(t["text"])))

    def tasks(self, open_only: bool = True, limit: int = 200, rec_id: str | None = None):
        where, args = [], []
        if open_only:
            where.append("t.done = 0")
        if rec_id:
            where.append("t.rec_id = ?")
            args.append(rec_id)
        sql = ("SELECT t.*, r.title, COALESCE(r.recorded_at, r.received_at) note_time FROM tasks t "
               "JOIN recordings r ON r.id = t.rec_id"
               + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY t.done, note_time DESC, t.idx LIMIT ?")
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, (*args, limit))]

    def set_task_done(self, task_id: int, done: bool) -> bool:
        with self.conn() as c:
            return c.execute("UPDATE tasks SET done = ?, done_at = ? WHERE id = ?",
                             (int(done), now() if done else None, task_id)).rowcount > 0

    def counts(self) -> dict:
        with self.conn() as c:
            rows = c.execute("SELECT status, COUNT(*) n FROM recordings GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}


def now() -> int:
    return int(time.time())
