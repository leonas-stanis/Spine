from __future__ import annotations

import asyncio
import threading
import time
import uuid
from dataclasses import dataclass, field


@dataclass
class Job:
    id: str
    label: str
    total: int = 0
    current: int = 0
    message: str = ""
    done: bool = False
    error: str | None = None
    redirect: str | None = None
    created: float = field(default_factory=time.time)


_jobs: dict[str, Job] = {}
_lock = threading.Lock()
_MAX_AGE = 900
_MAX_JOBS = 100
_tasks: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def _prune_locked(now: float) -> None:
    stale = [
        job_id
        for job_id, job in _jobs.items()
        if job.done and now - job.created > _MAX_AGE
    ]
    for job_id in stale:
        _jobs.pop(job_id, None)
    if len(_jobs) >= _MAX_JOBS:
        done_jobs = sorted(
            (job for job in _jobs.values() if job.done),
            key=lambda job: job.created,
        )
        for job in done_jobs[: max(1, len(_jobs) - _MAX_JOBS + 1)]:
            _jobs.pop(job.id, None)


def create_job(label: str, total: int = 0, message: str = "") -> Job:
    now = time.time()
    with _lock:
        _prune_locked(now)
        job = Job(
            id=uuid.uuid4().hex,
            label=label,
            total=max(0, int(total)),
            message=message,
            created=now,
        )
        _jobs[job.id] = job
        return job


def update_job(
    job_id: str,
    *,
    current: int | None = None,
    total: int | None = None,
    message: str | None = None,
) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        if total is not None:
            job.total = max(0, int(total))
        if current is not None:
            job.current = max(0, int(current))
            if job.total:
                job.current = min(job.current, job.total)
        if message is not None:
            job.message = message


def finish_job(
    job_id: str,
    *,
    redirect: str | None = None,
    error: str | None = None,
) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        if error:
            job.error = error
        if redirect:
            job.redirect = redirect
            if job.total:
                job.current = job.total
        job.done = True


def get_job(job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        return {
            "id": job.id,
            "label": job.label,
            "total": job.total,
            "current": job.current,
            "message": job.message,
            "done": job.done,
            "error": job.error,
            "redirect": job.redirect,
        }
