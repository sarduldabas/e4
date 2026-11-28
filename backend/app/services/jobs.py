"""Background jobs: one worker thread pool, one job per report at a time, progress stored in the jobs table."""
from __future__ import annotations

import logging
import threading
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from ..db import Database
from ..models import Job, Report, now

log = logging.getLogger("jobs")


class Busy(Exception):
    pass


class Progress:
    """Progress of one job. Besides the step and the counter it keeps when every step started and when each message was written, so the page can show
    how long each step took and how long a run has been going. A message may be a pair (German, English); the report's language picks one."""

    def __init__(self, db: Database, job_id: str):
        self._db, self.job_id, self._lock = db, job_id, threading.Lock()
        self._log: list[str] = []
        self._log_at: list[str] = []
        self._steps: list[list[str]] = []
        self._lang: str | None = None

    def _language(self, s) -> str:
        if self._lang is None:
            j = s.get(Job, self.job_id)
            r = s.get(Report, j.report_id) if j else None
            self._lang = (r.lang if r and r.lang else "de")
        return self._lang

    def update(self, step: str, done: int | None = None, total: int | None = None, message: "str | tuple[str, str] | None" = None) -> None:
        with self._lock:
            with self._db.session() as s:
                stamp = now().isoformat()
                if message:
                    text = message if isinstance(message, str) else (message[0] if self._language(s) == "de" else message[1])
                    self._log = (self._log + [text])[-30:]
                    self._log_at = (self._log_at + [stamp])[-30:]
                if not self._steps or self._steps[-1][0] != step:
                    self._steps.append([step, stamp])
                j = s.get(Job, self.job_id)
                if j:
                    p = dict(j.progress or {})
                    p["step"] = step
                    if done is not None:
                        p["done"] = done
                    if total is not None:
                        p["total"] = total
                    p["log"] = list(self._log)
                    p["log_at"] = list(self._log_at)
                    p["steps"] = [list(x) for x in self._steps]
                    p["updated_at"] = stamp
                    p.pop("sub", None)  # a new step starts without a count of its own
                    j.progress = p

    def sub(self, kind: str, done: int, total: int) -> None:
        """A count inside the current step ("sources", 3 of 8), for the page; the step's own counter is not touched."""
        with self._lock, self._db.session() as s:
            j = s.get(Job, self.job_id)
            if j:
                j.progress = {**(j.progress or {}), "sub": {"kind": kind, "done": done, "total": total}, "updated_at": now().isoformat()}

    def set_result(self, result: dict) -> None:
        """What the job achieved, for the page (e.g. the summary of an Ask AI change); kept with the progress."""
        with self._lock, self._db.session() as s:
            j = s.get(Job, self.job_id)
            if j:
                j.progress = {**(j.progress or {}), "result": result}


class JobRunner:
    def __init__(self, db: Database, workers: int = 2, inline: bool = False):
        self._db, self._inline = db, inline
        self._pool = None if inline else ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._futures: dict[str, Future] = {}
        self._lock = threading.Lock()

    def active(self, report_id: str) -> Job | None:
        with self._db.session() as s:
            return s.query(Job).filter(Job.report_id == report_id, Job.status.in_(["queued", "running"])).first()

    def submit(self, report_id: str, kind: str, fn: Callable[[Progress], None]) -> str:
        with self._lock:
            if self.active(report_id):
                raise Busy("another step is still running for this report")
            with self._db.session() as s:
                job = Job(report_id=report_id, kind=kind, status="queued", progress={"step": "queued", "log": []})
                s.add(job)
                s.flush()
                job_id = job.id
        if self._inline:
            self._execute(job_id, fn)
        else:
            self._futures[job_id] = self._pool.submit(self._execute, job_id, fn)
        return job_id

    def _execute(self, job_id: str, fn: Callable[[Progress], None]) -> None:
        with self._db.session() as s:
            j = s.get(Job, job_id)
            j.status, j.started_at = "running", now()
        prog = Progress(self._db, job_id)
        try:
            fn(prog)
            status, error = "done", None
        except Exception as e:  # noqa: BLE001  the job must always end in a final state
            log.error("job %s failed: %s", job_id, traceback.format_exc())
            status, error = "failed", f"{e.__class__.__name__}: {e}"[:1000]
        with self._db.session() as s:
            j = s.get(Job, job_id)
            j.status, j.error, j.finished_at = status, error, now()

    def wait(self, job_id: str, timeout: float = 120) -> None:
        f = self._futures.get(job_id)
        if f:
            f.result(timeout=timeout)

    def shutdown(self) -> None:
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def recover(self) -> None:
        """A job that was running when the service stopped can not continue: mark it failed so the user can start again."""
        with self._db.session() as s:
            for j in s.query(Job).filter(Job.status.in_(["queued", "running"])).all():
                j.status, j.error, j.finished_at = "failed", "Interrupted: the service was restarted.", now()
