"""Scheduler — APScheduler-based cron scheduling for item checks."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from tracker import db
from tracker.models import Item

log = logging.getLogger(__name__)


_DOW_NAMES = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


_DOW_NAME_SET = set(_DOW_NAMES)


def _standard_dow(field: str) -> str:
    """Translate numeric day-of-week (standard cron: 0/7=Sun, 1=Mon) to names.

    APScheduler 3's from_crontab numbers weekdays from 0=Mon, so "1-5" would run Tue-Sat
    and "7" is rejected. Names mean the same thing in both, so numeric list members are
    expanded to names; named members ("mon", "mon-fri") pass through unchanged.
    """
    if field == "*" or not any(ch.isdigit() for ch in field):
        return field
    out: list[str] = []
    for part in field.split(","):
        rng, slash, step = part.partition("/")
        lo_s, _, hi_s = rng.partition("-")
        if rng != "*" and not lo_s.isdigit() and not hi_s.isdigit():
            out.append(part)  # names only: APScheduler reads these the standard way
            continue
        if rng == "*":
            lo, hi = 0, 6
        elif lo_s.isdigit() and (not hi_s or hi_s.isdigit()):
            lo = int(lo_s)
            # "a/n" (no range) steps on through the end of the week, like "a-7/n"
            hi = int(hi_s) if hi_s else (7 if slash else lo)
        else:
            raise ValueError(f"Invalid day-of-week '{part}': don't mix names and numbers in a range")
        if lo > 7 or hi > 7 or lo > hi:
            raise ValueError(f"Invalid day-of-week '{part}' (use 0-7, 0 and 7 = Sunday)")
        if slash and not (step.isdigit() and int(step) > 0):
            raise ValueError(f"Invalid day-of-week step '{part}'")
        n = int(step) if slash else 1
        days = sorted({d % 7 for d in range(lo, hi + 1, n)})
        out.extend(_DOW_NAMES[d] for d in days)
    # De-duplicate while keeping order (APScheduler accepts repeated names, but keep it tidy)
    seen: set[str] = set()
    return ",".join(p for p in out if not (p in seen or seen.add(p)))


def parse_cron(cron_expr: str) -> CronTrigger:
    """CronTrigger for a standard 5-field crontab expression."""
    fields = cron_expr.split()
    if len(fields) != 5:
        raise ValueError(f"Wrong number of fields; got {len(fields)}, expected 5")
    fields[4] = _standard_dow(fields[4])
    return CronTrigger.from_crontab(" ".join(fields))


_WEEK_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_A_MONDAY = datetime(2024, 1, 1, tzinfo=timezone.utc)  # 2024-01-01 was a Monday


def _weekday_set(trigger: CronTrigger) -> list[str]:
    """Days of the week a 'minute 0, hour 0' trigger fires on, Monday first."""
    days, prev, now = set(), None, _A_MONDAY - timedelta(seconds=1)
    for _ in range(7):
        t = trigger.get_next_fire_time(prev, now)
        if t is None or t >= _A_MONDAY + timedelta(days=7):
            break
        days.add(_WEEK_ORDER[t.weekday()])
        prev, now = t, t + timedelta(seconds=1)
    return [d for d in _WEEK_ORDER if d in days]


def _names_field(days: list[str]) -> str:
    return "*" if len(days) == 7 else ",".join(days)


def _with_dow(fields: list[str], dow: str) -> str:
    return " ".join(fields[:4] + [dow])


def canonical_cron(cron_expr: str) -> str:
    """Validated cron with the weekday field written as names (standard cron meaning).

    Names read the same in standard cron and in APScheduler, so a stored schedule can
    never be reinterpreted again. Raises ValueError if the expression is invalid.
    """
    parse_cron(cron_expr)
    fields = cron_expr.split()
    if not any(ch.isdigit() for ch in fields[4]):
        return " ".join(fields)
    tz = timezone.utc
    days = _weekday_set(CronTrigger.from_crontab(f"0 0 * * {_standard_dow(fields[4])}", timezone=tz))
    return _with_dow(fields, _names_field(days))


def legacy_weekday_review(cron_expr: str) -> dict | None:
    """How a schedule saved before standard weekday numbering reads under each convention.

    Returns None when the weekday field has no numbers (nothing to decide). Otherwise:
    ``legacy``: what APScheduler ran (0=Mon), as a names-based cron, or None if it was
    rejected; ``standard``: the standard-cron reading (0/7=Sun) or None if invalid;
    ``same``: both readings give the same days.
    """
    fields = (cron_expr or "").split()
    if len(fields) != 5 or not any(ch.isdigit() for ch in fields[4]):
        return None
    tz = timezone.utc
    try:
        CronTrigger.from_crontab(cron_expr, timezone=tz)  # the old code path, unchanged
        legacy_days = _weekday_set(CronTrigger.from_crontab(f"0 0 * * {fields[4]}", timezone=tz))
        legacy = _with_dow(fields, _names_field(legacy_days))
    except Exception:
        legacy_days, legacy = None, None
    try:
        standard = canonical_cron(cron_expr)
        standard_days = _weekday_set(
            CronTrigger.from_crontab(f"0 0 * * {_standard_dow(fields[4])}", timezone=tz))
    except Exception:
        standard, standard_days = None, None
    return {"legacy": legacy, "standard": standard,
            "same": legacy_days is not None and legacy_days == standard_days}


def adopt_legacy_schedule(cron_expr: str) -> dict:
    """Item fields for a schedule written under the old weekday numbering.

    Keeps what actually ran (or keeps it off if the old parser rejected it) and marks the
    item for review, unless both readings agree.
    """
    review = legacy_weekday_review(cron_expr)
    if review is None:
        return {"check_schedule": cron_expr}
    if review["same"]:
        return {"check_schedule": review["legacy"]}
    return {"check_schedule": review["legacy"] or "", "schedule_legacy": cron_expr,
            "schedule_review": "pending"}


class CheckScheduler:
    """Manages cron jobs for all active items."""

    def __init__(self, tracker) -> None:
        self._tracker = tracker
        self._scheduler = AsyncIOScheduler()

    async def start(self) -> None:
        """Load all active items and register their cron jobs."""
        items = await db.list_items(active_only=True)
        for item in items:
            if item.check_schedule:
                self.add_job(item)

        # Schedule digests
        self._schedule_digests(items)

        self._scheduler.start()
        log.info("Scheduler started with %d jobs", len(self._scheduler.get_jobs()))

    def stop(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def add_job(self, item: Item) -> None:
        """Add or replace a cron job for an item."""
        job_id = f"check_{item.id}"
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)

        if not item.check_schedule or not item.active:
            return

        try:
            trigger = parse_cron(item.check_schedule)
            self._scheduler.add_job(
                self._run_check, trigger,
                args=[item.id], id=job_id,
                name=f"Check: {item.name or item.url}",
                replace_existing=True,
            )
            log.info("Scheduled item %d: %s", item.id, item.check_schedule)
        except Exception as e:
            log.error("Invalid cron '%s' for item %d: %s", item.check_schedule, item.id, e)

    def remove_job(self, item_id: int) -> None:
        job_id = f"check_{item_id}"
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)

    @property
    def running(self) -> bool:
        return self._scheduler.running

    @property
    def timezone(self) -> str:
        return str(self._scheduler.timezone)

    def next_run_time(self, item_id: int) -> datetime | None:
        """When the item's check job fires next, or None if it has no job."""
        job = self._scheduler.get_job(f"check_{item_id}")
        return job.next_run_time if job else None

    async def _run_check(self, item_id: int) -> None:
        """Execute a check — errors are isolated per item."""
        try:
            item = await db.get_item(item_id)
            if not item or not item.active:
                # Paused or deleted since the job was registered: stop firing.
                self.remove_job(item_id)
                return
            diff = await self._tracker.check_item(item_id)
            log.info("Checked item %d: %s", item_id, diff.diff_type)
        except Exception as e:
            log.error("Check failed for item %d: %s", item_id, e)

    def _schedule_digests(self, items: list[Item]) -> None:
        """Schedule digest jobs based on item digest configs."""
        seen = set()
        for item in items:
            dc = item.digest_config
            if not dc.get("enabled"):
                continue
            freq = dc.get("frequency", "weekly")
            day = dc.get("day", "monday")
            time_str = dc.get("time", "09:00")
            backend = dc.get("backend", "smtp")

            key = (freq, day, time_str, backend)
            if key in seen:
                continue
            seen.add(key)

            try:
                h, m = time_str.split(":")
                if freq == "weekly":
                    day_map = {"monday": "mon", "tuesday": "tue", "wednesday": "wed",
                               "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun"}
                    trigger = CronTrigger(day_of_week=day_map.get(day, "mon"),
                                          hour=int(h), minute=int(m))
                else:
                    trigger = CronTrigger(day=1, hour=int(h), minute=int(m))

                job_id = f"digest_{freq}_{day}_{time_str}_{backend}"
                self._scheduler.add_job(
                    self._run_digest, trigger,
                    args=[freq, backend],
                    id=job_id, name=f"Digest: {freq}",
                    replace_existing=True,
                )
            except Exception as e:
                log.error("Failed to schedule digest: %s", e)

    async def _run_digest(self, frequency: str, backend: str) -> None:
        try:
            from tracker.digest import run_digest
            await run_digest(frequency)
        except Exception as e:
            log.error("Digest failed: %s", e)


def validate_cron(cron_expr: str) -> str | None:
    """Return an error message if the cron expression can't be scheduled, else None."""
    try:
        parse_cron(cron_expr)
    except Exception as e:  # APScheduler raises ValueError/KeyError variants
        return str(e) or "Invalid cron expression"
    return None


def preview_schedule(cron_expr: str, count: int = 5) -> list[str]:
    """Return next N run times for a cron expression."""
    trigger = parse_cron(cron_expr)
    now = datetime.now(timezone.utc)
    previous = None
    times = []
    for _ in range(max(0, min(int(count), 50))):
        next_time = trigger.get_next_fire_time(previous, now)
        if next_time is None:
            break
        times.append(next_time.isoformat())
        # get_next_fire_time is inclusive of `now`, so step past the last result.
        previous = next_time
        now = next_time + timedelta(seconds=1)
    return times
