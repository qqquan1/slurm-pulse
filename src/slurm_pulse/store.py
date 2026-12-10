"""SQLite persistence for job transitions, progress samples and GPU idle counts."""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .models import TERMINAL_STATES, Event, Job


def _epoch_text(value) -> str:
    if not value:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))
    except (TypeError, ValueError, OSError):
        return ""


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _db(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    name TEXT,
                    user TEXT,
                    state TEXT,
                    first_seen REAL,
                    last_seen REAL,
                    started_at REAL,
                    ended_at REAL,
                    elapsed_seconds INTEGER,
                    time_limit_seconds INTEGER,
                    stdout_path TEXT,
                    exit_code TEXT,
                    node_list TEXT,
                    partition TEXT,
                    gres TEXT,
                    notified_state TEXT,
                    last_progress REAL,
                    last_progress_ts REAL,
                    last_progress_text TEXT,
                    start_epoch REAL,
                    submit_epoch REAL,
                    end_epoch REAL
                );
                CREATE TABLE IF NOT EXISTS gpu_idle (
                    node TEXT,
                    gpu_index INTEGER,
                    idle_count INTEGER DEFAULT 0,
                    last_util INTEGER,
                    last_seen REAL,
                    PRIMARY KEY (node, gpu_index)
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL,
                    kind TEXT,
                    job_id TEXT,
                    title TEXT,
                    body TEXT,
                    dedupe_key TEXT UNIQUE,
                    notified INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )
            # Migrate databases created by earlier versions in place.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            for name, declaration in (
                ("start_epoch", "REAL"),
                ("submit_epoch", "REAL"),
                ("end_epoch", "REAL"),
                ("node_list", "TEXT"),
                ("partition", "TEXT"),
                ("gres", "TEXT"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")

    def get_job(self, job_id: str) -> sqlite3.Row | None:
        with self._db() as db:
            return db.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()

    def recent_jobs(self, limit: int = 40) -> list[Job]:
        """Terminal jobs kept locally, newest first, for display after restart."""
        states = sorted(TERMINAL_STATES)
        placeholders = ",".join("?" for _ in states)
        with self._db() as db:
            rows = db.execute(
                f"""
                SELECT * FROM jobs
                WHERE state IN ({placeholders})
                ORDER BY COALESCE(end_epoch, ended_at, last_seen) DESC
                LIMIT ?
                """,
                (*states, limit),
            ).fetchall()
        jobs: list[Job] = []
        for row in rows:
            job = Job(
                job_id=row["job_id"],
                name=row["name"] or "",
                user=row["user"] or "",
                state=row["state"] or "",
                partition=row["partition"] or "",
                elapsed_seconds=row["elapsed_seconds"],
                time_limit_seconds=row["time_limit_seconds"],
                start_time=_epoch_text(row["start_epoch"]),
                submit_time=_epoch_text(row["submit_epoch"]),
                end_time=_epoch_text(row["end_epoch"]),
                node_list=row["node_list"] or "",
                gres=row["gres"] or "",
                stdout_path=row["stdout_path"] or "",
                exit_code=row["exit_code"] or "",
                progress_fraction=row["last_progress"],
                progress_text=row["last_progress_text"] or "",
                progress_updated_ts=row["last_progress_ts"],
                source="history",
            )
            if job.is_terminal:
                jobs.append(job)
        return jobs

    def upsert_job(self, job: Job, now: float | None = None) -> None:
        now = now or time.time()
        state = job.state_normalized
        with self._db() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id = ?", (job.job_id,)).fetchone()
            if row is None:
                db.execute(
                    """
                    INSERT INTO jobs (
                        job_id, name, user, state, first_seen, last_seen,
                        started_at, ended_at, elapsed_seconds, time_limit_seconds,
                        stdout_path, exit_code, start_epoch, submit_epoch, end_epoch,
                        node_list, partition, gres
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job.job_id,
                        job.name,
                        job.user,
                        state,
                        now,
                        now,
                        job.start_epoch or (now if state == "RUNNING" else None),
                        now if job.is_terminal else None,
                        job.elapsed_seconds,
                        job.time_limit_seconds,
                        job.stdout_path,
                        job.exit_code,
                        job.start_epoch,
                        job.submit_epoch,
                        job.end_epoch,
                        job.node_list,
                        job.partition,
                        job.gres,
                    ),
                )
                return

            started_at = row["started_at"]
            if started_at is None and state == "RUNNING":
                started_at = job.start_epoch or now
            ended_at = row["ended_at"]
            if ended_at is None and job.is_terminal:
                ended_at = job.end_epoch or now

            db.execute(
                """
                UPDATE jobs SET
                    name = ?, user = ?, state = ?, last_seen = ?,
                    started_at = ?, ended_at = ?,
                    elapsed_seconds = ?, time_limit_seconds = ?,
                    stdout_path = COALESCE(NULLIF(?, ''), stdout_path),
                    exit_code = COALESCE(NULLIF(?, ''), exit_code),
                    start_epoch = COALESCE(?, start_epoch),
                    submit_epoch = COALESCE(?, submit_epoch),
                    end_epoch = COALESCE(?, end_epoch),
                    node_list = COALESCE(NULLIF(?, ''), node_list),
                    partition = COALESCE(NULLIF(?, ''), partition),
                    gres = COALESCE(NULLIF(?, ''), gres)
                WHERE job_id = ?
                """,
                (
                    job.name or row["name"],
                    job.user or row["user"],
                    state,
                    now,
                    started_at,
                    ended_at,
                    job.elapsed_seconds,
                    job.time_limit_seconds,
                    job.stdout_path,
                    job.exit_code,
                    job.start_epoch,
                    job.submit_epoch,
                    job.end_epoch,
                    job.node_list,
                    job.partition,
                    job.gres,
                    job.job_id,
                ),
            )

    def set_notified_state(self, job_id: str, state: str) -> None:
        with self._db() as db:
            db.execute("UPDATE jobs SET notified_state = ? WHERE job_id = ?", (state, job_id))

    def reset_job_for_new_run(self, job: Job, now: float) -> None:
        """Replace a terminal row when Slurm reuses the same numerical JobID."""
        state = job.state_normalized
        with self._db() as db:
            db.execute(
                """
                UPDATE jobs SET
                    name = ?, user = ?, state = ?, first_seen = ?, last_seen = ?,
                    started_at = ?, ended_at = NULL,
                    elapsed_seconds = ?, time_limit_seconds = ?,
                    stdout_path = COALESCE(NULLIF(?, ''), stdout_path),
                    exit_code = '',
                    notified_state = NULL,
                    last_progress = NULL, last_progress_ts = NULL, last_progress_text = NULL,
                    start_epoch = ?, submit_epoch = ?, end_epoch = NULL,
                    node_list = ?, partition = ?, gres = ?
                WHERE job_id = ?
                """,
                (
                    job.name,
                    job.user,
                    state,
                    now,
                    now,
                    job.start_epoch or (now if state == "RUNNING" else None),
                    job.elapsed_seconds,
                    job.time_limit_seconds,
                    job.stdout_path,
                    job.start_epoch,
                    job.submit_epoch,
                    job.node_list,
                    job.partition,
                    job.gres,
                    job.job_id,
                ),
            )

    def get_meta(self, key: str) -> str:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else ""

    def get_meta_float(self, key: str) -> float | None:
        value = self.get_meta(key)
        try:
            return float(value) if value else None
        except ValueError:
            return None

    def set_meta(self, key: str, value: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def update_progress(self, job_id: str, fraction: float, text: str, now: float) -> None:
        with self._db() as db:
            db.execute(
                """
                UPDATE jobs SET last_progress = ?, last_progress_ts = ?, last_progress_text = ?
                WHERE job_id = ?
                """,
                (fraction, now, text, job_id),
            )

    def get_progress(self, job_id: str) -> tuple[float | None, float | None, str]:
        with self._db() as db:
            row = db.execute(
                "SELECT last_progress, last_progress_ts, last_progress_text FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            return None, None, ""
        return row["last_progress"], row["last_progress_ts"], row["last_progress_text"] or ""

    def record_event(self, event: Event) -> int | None:
        try:
            with self._db() as db:
                cursor = db.execute(
                    """
                    INSERT INTO events (ts, kind, job_id, title, body, dedupe_key, notified)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        event.timestamp or time.time(),
                        event.kind,
                        event.job_id,
                        event.title,
                        event.body,
                        event.dedupe_key or f"{event.kind}:{event.job_id}:{event.timestamp}",
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError:
            return None

    def pending_events(self, limit: int = 20) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE notified = 0 ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_event_notified(self, event_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE events SET notified = 1 WHERE id = ?", (event_id,))

    def recent_events(self, limit: int = 100) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def events_for_job(self, job_id: str, limit: int = 50) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE job_id = ? ORDER BY id DESC LIMIT ?",
                (job_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_gpu_idle_count(self, node: str, gpu_index: int) -> int:
        with self._db() as db:
            row = db.execute(
                "SELECT idle_count FROM gpu_idle WHERE node = ? AND gpu_index = ?",
                (node, gpu_index),
            ).fetchone()
        return int(row["idle_count"]) if row else 0

    def update_gpu_idle(
        self,
        node: str,
        gpu_index: int,
        utilization: int,
        idle_util: int,
        idle_samples: int,
        now: float,
    ) -> tuple[int, bool]:
        """Return ``(consecutive_idle_samples, just_crossed_threshold)``."""
        with self._db() as db:
            row = db.execute(
                "SELECT idle_count FROM gpu_idle WHERE node = ? AND gpu_index = ?",
                (node, gpu_index),
            ).fetchone()
            previous = int(row["idle_count"]) if row else 0
            count = previous + 1 if utilization < idle_util else 0
            db.execute(
                """
                INSERT INTO gpu_idle (node, gpu_index, idle_count, last_util, last_seen)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(node, gpu_index) DO UPDATE SET
                    idle_count = excluded.idle_count,
                    last_util = excluded.last_util,
                    last_seen = excluded.last_seen
                """,
                (node, gpu_index, count, utilization, now),
            )
        return count, count == idle_samples

    def reset_gpu_idle(self, node: str, gpu_index: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM gpu_idle WHERE node = ? AND gpu_index = ?", (node, gpu_index))

    def prune(self, days: int = 14) -> None:
        cutoff = time.time() - days * 86400
        with self._db() as db:
            db.execute("DELETE FROM jobs WHERE last_seen < ?", (cutoff,))
            db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
