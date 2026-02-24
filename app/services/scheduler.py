from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import CrawlRun, Watch
from app.services.coordinator import MarketCoordinator


@dataclass(slots=True)
class SchedulerState:
    running: bool


class CrawlScheduler:
    def __init__(
        self,
        coordinator: MarketCoordinator,
        poll_interval_minutes: int,
        on_cycle_complete: Callable[[datetime, datetime], None] | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.poll_interval_minutes = poll_interval_minutes
        self.on_cycle_complete = on_cycle_complete
        self.scheduler = AsyncIOScheduler()
        self._lock = asyncio.Lock()
        self.state = SchedulerState(running=False)

    def start(self) -> None:
        if self.state.running:
            return

        self.scheduler.add_job(self.run_cycle, "interval", minutes=self.poll_interval_minutes, id="crawl-cycle")
        self.scheduler.start()
        self.state.running = True

    def shutdown(self) -> None:
        if not self.state.running:
            return
        self.scheduler.shutdown(wait=False)
        self.state.running = False

    async def _run_cycle(self, force: bool) -> None:
        if self._lock.locked():
            return

        cycle_started_at = datetime.now(timezone.utc)
        async with self._lock:
            session = SessionLocal()
            try:
                watches = session.scalars(select(Watch).where(Watch.enabled.is_(True))).all()
                due_watches = watches if force else _pick_due_watches(
                    session=session,
                    watches=watches,
                    now=cycle_started_at,
                    fallback_interval_minutes=self.poll_interval_minutes,
                )
                for watch in due_watches:
                    self.coordinator.crawl_watch(session, watch)
            finally:
                session.close()

        if self.on_cycle_complete is not None:
            cycle_finished_at = datetime.now(timezone.utc)
            try:
                self.on_cycle_complete(cycle_started_at, cycle_finished_at)
            except Exception:
                # Notification hooks must not crash scheduler cycles.
                pass

    async def run_cycle(self, force: bool = False) -> None:
        await self._run_cycle(force=force)


def _pick_due_watches(
    session,
    watches: list[Watch],
    now: datetime,
    fallback_interval_minutes: int,
) -> list[Watch]:
    if not watches:
        return []

    watch_ids = [watch.id for watch in watches]
    last_runs = {
        int(watch_id): started_at
        for watch_id, started_at in session.execute(
            select(CrawlRun.watch_id, func.max(CrawlRun.started_at))
            .where(CrawlRun.watch_id.in_(watch_ids))
            .group_by(CrawlRun.watch_id)
        ).all()
        if watch_id is not None and started_at is not None
    }

    due: list[Watch] = []
    for watch in watches:
        interval = watch.poll_interval_minutes if watch.poll_interval_minutes > 0 else fallback_interval_minutes
        if interval <= 0:
            due.append(watch)
            continue

        last_run = last_runs.get(watch.id)
        if last_run is None:
            due.append(watch)
            continue

        if last_run.tzinfo is None:
            last_run = last_run.replace(tzinfo=timezone.utc)
        if now - last_run >= timedelta(minutes=interval):
            due.append(watch)

    return due
