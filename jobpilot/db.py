"""SQLite tracker. Every status change is checked against TRANSITIONS and written to an event log."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .models import Job, MatchResult, Status, TailoredPacket, TRANSITIONS, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  key TEXT PRIMARY KEY,
  source TEXT, external_id TEXT, company TEXT, title TEXT, location TEXT, remote INTEGER,
  url TEXT, apply_url TEXT, ats TEXT, description TEXT, salary TEXT, posted_at TEXT,
  discovered_at TEXT, status TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS matches (
  job_key TEXT PRIMARY KEY REFERENCES jobs(key),
  prefilter REAL, score INTEGER, rank REAL, payload TEXT, model TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS packets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_key TEXT REFERENCES jobs(key),
  payload TEXT, resume_file TEXT, content_hash TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_key TEXT REFERENCES jobs(key),
  packet_id INTEGER REFERENCES packets(id),
  content_hash TEXT NOT NULL,
  decision TEXT NOT NULL,          -- approved | rejected
  note TEXT, decided_by TEXT, created_at TEXT,
  consumed_at TEXT                 -- set when a submission uses it; an approval is single-use
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_key TEXT, kind TEXT, detail TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""


class TransitionError(ValueError):
    pass


class Tracker:
    def __init__(self, path: str | Path):
        self.path = str(path)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---- jobs -------------------------------------------------------------
    def upsert_job(self, job: Job) -> bool:
        """Insert a new job; on repeat discovery refresh text fields but keep status. Returns True if new."""
        with self._conn() as c:
            row = c.execute("SELECT key FROM jobs WHERE key=?", (job.key,)).fetchone()
            d = job.model_dump()
            if row:
                c.execute(
                    "UPDATE jobs SET title=?, location=?, description=?, salary=?, apply_url=COALESCE(NULLIF(?, ''), apply_url) WHERE key=?",
                    (d["title"], d["location"], d["description"], d["salary"], d["apply_url"], job.key),
                )
                st = c.execute("SELECT status FROM jobs WHERE key=?", (job.key,)).fetchone()["status"]
                if st == Status.CLOSED.value:          # listed again: reopen it for scoring
                    c.execute("UPDATE jobs SET status=?, updated_at=? WHERE key=?",
                              (Status.DISCOVERED.value, now(), job.key))
                    self._event(c, job.key, "status:discovered", "reopened: the posting is listed again")
                return False
            c.execute(
                """INSERT INTO jobs (key, source, external_id, company, title, location, remote, url, apply_url, ats,
                   description, salary, posted_at, discovered_at, status, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (job.key, d["source"], d["external_id"], d["company"], d["title"], d["location"],
                 None if d["remote"] is None else int(d["remote"]), d["url"], d["apply_url"], d["ats"],
                 d["description"], d["salary"], d["posted_at"], d["discovered_at"], Status.DISCOVERED.value, now()),
            )
            self._event(c, job.key, "discovered", job.source)
            return True

    def has_job(self, key: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM jobs WHERE key=?", (key,)).fetchone() is not None

    def get_job(self, key: str) -> tuple[Job, Status]:
        with self._conn() as c:
            r = c.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
        if not r:
            raise KeyError(key)
        return self._row_to_job(r), Status(r["status"])

    def list_jobs(self, statuses: list[Status] | None = None, limit: int = 500) -> list[dict]:
        q = """SELECT j.*, m.score, m.rank, m.prefilter FROM jobs j LEFT JOIN matches m ON m.job_key=j.key"""
        args: list = []
        if statuses:
            q += f" WHERE j.status IN ({','.join('?' * len(statuses))})"
            args = [s.value for s in statuses]
        q += " ORDER BY COALESCE(m.rank, m.score, -1) DESC, j.discovered_at DESC LIMIT ?"
        args.append(limit)
        with self._conn() as c:
            return [dict(r) for r in c.execute(q, args)]

    def ats_jobs(self, ats: str, slug: str, statuses: list[Status]) -> list[dict]:
        """Tracked jobs that point at one company's ATS board (also ones found via job boards)."""
        q = (f"SELECT key, external_id, status, title FROM jobs WHERE ats=? AND external_id LIKE ? "
             f"AND status IN ({','.join('?' * len(statuses))})")
        with self._conn() as c:
            return [dict(r) for r in c.execute(q, (ats, f"{slug}/%", *[s.value for s in statuses]))]

    def set_status(self, key: str, new: Status, detail: str = "") -> None:
        with self._conn() as c:
            r = c.execute("SELECT status FROM jobs WHERE key=?", (key,)).fetchone()
            if not r:
                raise KeyError(key)
            cur = Status(r["status"])
            if new not in TRANSITIONS[cur]:
                raise TransitionError(f"{key}: {cur.value} -> {new.value} not allowed")
            c.execute("UPDATE jobs SET status=?, updated_at=? WHERE key=?", (new.value, now(), key))
            self._event(c, key, f"status:{new.value}", detail)

    # ---- matches ----------------------------------------------------------
    def save_match(self, key: str, prefilter: float, result: MatchResult | None, model: str = "") -> None:
        with self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO matches (job_key, prefilter, score, rank, payload, model, created_at) VALUES (?,?,?,?,?,?,?)",
                (key, prefilter, result.score if result else None, result.final_rank if result else None,
                 result.model_dump_json() if result else None, model, now()),
            )

    def get_match(self, key: str) -> MatchResult | None:
        with self._conn() as c:
            r = c.execute("SELECT payload FROM matches WHERE job_key=?", (key,)).fetchone()
        return MatchResult.model_validate_json(r["payload"]) if r and r["payload"] else None

    # ---- packets & approvals ---------------------------------------------
    def save_packet(self, key: str, packet: TailoredPacket, resume_file: str, content_hash: str) -> int:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO packets (job_key, payload, resume_file, content_hash, created_at) VALUES (?,?,?,?,?)",
                (key, packet.model_dump_json(), resume_file, content_hash, now()),
            )
            self._event(c, key, "packet", f"id={cur.lastrowid} hash={content_hash[:12]}")
            return int(cur.lastrowid)

    def latest_packet(self, key: str) -> tuple[int, TailoredPacket, str, str] | None:
        with self._conn() as c:
            r = c.execute(
                "SELECT * FROM packets WHERE job_key=? ORDER BY id DESC LIMIT 1", (key,)
            ).fetchone()
        if not r:
            return None
        return r["id"], TailoredPacket.model_validate_json(r["payload"]), r["resume_file"], r["content_hash"]

    def record_decision(self, key: str, packet_id: int, content_hash: str, approved: bool,
                        note: str = "", decided_by: str = "human") -> int:
        with self._conn() as c:
            cur = c.execute(
                """INSERT INTO approvals (job_key, packet_id, content_hash, decision, note, decided_by, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (key, packet_id, content_hash, "approved" if approved else "rejected", note, decided_by, now()),
            )
            self._event(c, key, "approval" if approved else "rejection", note)
            return int(cur.lastrowid)

    def find_unconsumed_approval(self, key: str, content_hash: str) -> int | None:
        with self._conn() as c:
            r = c.execute(
                """SELECT id FROM approvals WHERE job_key=? AND content_hash=? AND decision='approved'
                   AND consumed_at IS NULL ORDER BY id DESC LIMIT 1""",
                (key, content_hash),
            ).fetchone()
        return int(r["id"]) if r else None

    def consume_approval(self, approval_id: int) -> None:
        with self._conn() as c:
            n = c.execute(
                "UPDATE approvals SET consumed_at=? WHERE id=? AND consumed_at IS NULL", (now(), approval_id)
            ).rowcount
            if n != 1:
                raise RuntimeError("approval already consumed")

    def revoke_approvals(self, key: str) -> int:
        """Use up any unconsumed approvals so a dropped job can't be submitted on an old approval."""
        with self._conn() as c:
            return c.execute("UPDATE approvals SET consumed_at=? WHERE job_key=? AND consumed_at IS NULL",
                             (now(), key)).rowcount

    def drop(self, key: str, reason: str) -> None:
        self.set_status(key, Status.NOT_PURSUING, reason)
        self.revoke_approvals(key)

    def dropped_roles(self) -> dict[tuple[str, str], tuple[str, str]]:
        """{(company, normalized title): (key, reason)} for every job you marked not pursuing."""
        from .models import role_signature
        out = {}
        with self._conn() as c:
            for r in c.execute("SELECT key, company, title FROM jobs WHERE status=?", (Status.NOT_PURSUING.value,)):
                e = c.execute("SELECT detail FROM events WHERE job_key=? AND kind=? ORDER BY id DESC LIMIT 1",
                              (r["key"], f"status:{Status.NOT_PURSUING.value}")).fetchone()
                out[role_signature(r["company"], r["title"])] = (r["key"], (e["detail"] if e else "") or "")
        return out

    # ---- events -----------------------------------------------------------
    def log(self, key: str | None, kind: str, detail: str = "") -> None:
        with self._conn() as c:
            self._event(c, key, kind, detail)

    def events(self, key: str | None = None, limit: int = 200) -> list[dict]:
        with self._conn() as c:
            if key:
                rows = c.execute("SELECT * FROM events WHERE job_key=? ORDER BY id DESC LIMIT ?", (key, limit))
            else:
                rows = c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._conn() as c:
            return {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}

    @staticmethod
    def _event(c, key, kind, detail):
        c.execute("INSERT INTO events (job_key, kind, detail, created_at) VALUES (?,?,?,?)",
                  (key, kind, detail, now()))

    @staticmethod
    def _row_to_job(r) -> Job:
        d = dict(r)
        d["remote"] = None if d["remote"] is None else bool(d["remote"])
        return Job.model_validate({k: d[k] for k in Job.model_fields if k in d})


def dumps(o) -> str:
    return json.dumps(o, indent=2, default=str)
