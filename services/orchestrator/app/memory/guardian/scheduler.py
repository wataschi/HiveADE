"""Cron-like scheduled Guardian maintenance jobs."""
from __future__ import annotations

from datetime import datetime, timezone

from app.config import settings
from app.logging.structured import log_event


def _parse_cron_field(field: str, value: int, *, is_dow: bool = False) -> bool:
    if field == "*":
        return True
    for part in field.split(","):
        part = part.strip()
        if part == "*":
            return True
        if is_dow:
            cron_val = value  # value already mapped to cron dow
        else:
            cron_val = value
        if part.isdigit() and int(part) == cron_val:
            return True
        if "/" in part:
            base, step = part.split("/", 1)
            if base == "*" and step.isdigit() and value % int(step) == 0:
                return True
    return False


def cron_matches(cron: str, when: datetime | None = None) -> bool:
    """Мінімальний cron matcher (5 полів: min hour dom month dow)."""
    parts = cron.strip().split()
    if len(parts) != 5:
        return False
    now = when or datetime.now(timezone.utc)
    minute, hour, dom, month, dow = parts
    cron_dow = (now.weekday() + 1) % 7  # Python Mon=0 → cron Sun=0
    if not _parse_cron_field(minute, now.minute):
        return False
    if not _parse_cron_field(hour, now.hour):
        return False
    if not _parse_cron_field(dom, now.day):
        return False
    if not _parse_cron_field(month, now.month):
        return False
    if not _parse_cron_field(dow, cron_dow, is_dow=True):
        return False
    return True


def due_maintenance_jobs(when: datetime | None = None) -> list[str]:
    """Повертає імена job, які мають виконатись зараз."""
    now = when or datetime.now(timezone.utc)
    jobs: list[str] = []
    interval_h = max(1, settings.memory_guardian_interval_seconds // 3600)
    if now.minute == 0 and now.hour % interval_h == 0:
        jobs.append("incremental")
    if cron_matches(settings.memory_guardian_full_cron, now):
        jobs.append("full_semantic")
    if cron_matches("0 4 1 * *", now):
        jobs.append("vector_full")
    if cron_matches("0 5 1 * *", now):
        jobs.append("archive_purge")
    return jobs


def log_scheduled_job(job: str) -> None:
    log_event("memory_guardian_scheduled_job", job=job)
