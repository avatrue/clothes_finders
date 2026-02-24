from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.agents.base import MarketAgent, ScrapedItem
from app.models import CrawlRun, Listing, ListingEvent, ListingPriceHistory, Watch, WatchState

PRICE_DROP_EVENT_COOLDOWN = timedelta(hours=1)
MIN_PRICE_DROP_RATIO_BY_SOURCE: dict[str, float] = {"palette": 0.05}


@dataclass(slots=True)
class CrawlResult:
    run_id: int
    source: str
    status: str
    items_fetched: int
    new_items: int
    price_drops: int
    error_message: str | None


class MarketCoordinator:
    def __init__(self, agents: dict[str, MarketAgent], max_items_per_watch: int) -> None:
        self.agents = agents
        self.max_items_per_watch = max_items_per_watch

    def crawl_watch(self, session: Session, watch: Watch) -> CrawlResult:
        now = datetime.now(timezone.utc)
        run = CrawlRun(
            watch_id=watch.id,
            source=watch.source,
            query=watch.query,
            started_at=now,
            status="running",
        )
        session.add(run)
        session.flush()

        new_items = 0
        price_drops = 0
        items_fetched = 0

        try:
            agent = self.agents.get(watch.source)
            if agent is None:
                raise RuntimeError(f"No agent registered for source={watch.source}")

            items = agent.fetch(
                query=watch.query,
                search_url=watch.search_url,
                max_items=self.max_items_per_watch,
            )
            items_fetched = len(items)
            state = session.scalar(select(WatchState).where(WatchState.watch_id == watch.id))
            previous_snapshot = _load_snapshot(state.snapshot_json if state is not None else None)

            for item in items:
                previous = previous_snapshot.get(item.external_id)
                previous_price = _snapshot_price(previous)
                previous_sold_out = _snapshot_sold_out(previous)

                listing = session.scalar(
                    select(Listing).where(
                        Listing.watch_id == watch.id,
                        Listing.source == watch.source,
                        Listing.external_id == item.external_id,
                    )
                )
                old_listing_price = listing.last_price if listing is not None else None

                if listing is None:
                    listing = Listing(
                        watch_id=watch.id,
                        source=watch.source,
                        external_id=item.external_id,
                        title=item.title[:400],
                        item_url=item.url,
                        image_url=item.image_url,
                        currency=item.currency,
                        last_price=item.price,
                        is_sold_out=bool(item.sold_out) if item.sold_out is not None else False,
                        first_seen_at=now,
                        last_seen_at=now,
                        listed_at=item.listed_at,
                        raw_json=_safe_json(item.raw),
                    )
                    session.add(listing)
                else:
                    listing.title = item.title[:400]
                    listing.item_url = item.url
                    listing.image_url = item.image_url
                    listing.currency = item.currency
                    listing.last_seen_at = now
                    if item.listed_at is not None:
                        listing.listed_at = item.listed_at
                    if item.price is not None:
                        listing.last_price = item.price
                    if item.sold_out is not None:
                        listing.is_sold_out = bool(item.sold_out)
                    listing.raw_json = _safe_json(item.raw)

                session.flush()
                if previous is None:
                    session.add(
                        ListingEvent(
                            listing_id=listing.id,
                            run_id=run.id,
                            watch_id=watch.id,
                            source=watch.source,
                            event_type="NEW",
                            old_price=None,
                            new_price=item.price,
                            created_at=now,
                        )
                    )
                    new_items += 1
                elif previous_price is not None and item.price is not None and item.price < previous_price:
                    if _should_emit_price_drop_event(
                        session=session,
                        listing_id=listing.id,
                        source=watch.source,
                        previous_price=previous_price,
                        new_price=item.price,
                        now=now,
                    ):
                        session.add(
                            ListingEvent(
                                listing_id=listing.id,
                                run_id=run.id,
                                watch_id=watch.id,
                                source=watch.source,
                                event_type="PRICE_DROP",
                                old_price=previous_price,
                                new_price=item.price,
                                created_at=now,
                            )
                        )
                        price_drops += 1

                if previous is not None and previous_sold_out is not None and item.sold_out is not None:
                    if (not previous_sold_out) and bool(item.sold_out):
                        session.add(
                            ListingEvent(
                                listing_id=listing.id,
                                run_id=run.id,
                                watch_id=watch.id,
                                source=watch.source,
                                event_type="SOLD_OUT",
                                old_price=item.price,
                                new_price=item.price,
                                created_at=now,
                            )
                        )
                    elif previous_sold_out and (not bool(item.sold_out)):
                        session.add(
                            ListingEvent(
                                listing_id=listing.id,
                                run_id=run.id,
                                watch_id=watch.id,
                                source=watch.source,
                                event_type="RESTOCK",
                                old_price=item.price,
                                new_price=item.price,
                                created_at=now,
                            )
                        )

                has_price_history = session.scalar(
                    select(ListingPriceHistory.id)
                    .where(ListingPriceHistory.listing_id == listing.id)
                    .limit(1)
                )
                if item.price is not None and (
                    old_listing_price is None or old_listing_price != item.price or has_price_history is None
                ):
                    session.add(
                        ListingPriceHistory(
                            listing_id=listing.id,
                            run_id=run.id,
                            watch_id=watch.id,
                            source=watch.source,
                            previous_price=old_listing_price,
                            price=item.price,
                            captured_at=now,
                        )
                    )

            if state is None:
                state = WatchState(watch_id=watch.id, source=watch.source, snapshot_json="{}")
                session.add(state)
            state.source = watch.source
            state.snapshot_json = _safe_json(_build_snapshot(items))
            state.updated_at = now

            run.status = "success"
            run.items_fetched = items_fetched
            run.new_items = new_items
            run.price_drops = price_drops
            run.finished_at = datetime.now(timezone.utc)
            session.commit()
        except Exception as exc:
            session.rollback()
            # Reattach run record to session after rollback.
            run = session.merge(run)
            run.status = "failed"
            run.error_message = str(exc)
            run.items_fetched = items_fetched
            run.new_items = new_items
            run.price_drops = price_drops
            run.finished_at = datetime.now(timezone.utc)
            session.commit()

        return CrawlResult(
            run_id=run.id,
            source=watch.source,
            status=run.status,
            items_fetched=run.items_fetched,
            new_items=run.new_items,
            price_drops=run.price_drops,
            error_message=run.error_message,
        )



def _safe_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _build_snapshot(items: list[ScrapedItem]) -> dict[str, dict]:
    snapshot: dict[str, dict] = {}
    for item in items:
        snapshot[item.external_id] = {
            "price": item.price,
            "title": item.title,
            "url": item.url,
            "image_url": item.image_url,
            "currency": item.currency,
            "listed_at": item.listed_at.isoformat() if item.listed_at is not None else None,
            "sold_out": item.sold_out,
        }
    return snapshot


def _load_snapshot(raw: str | None) -> dict[str, dict]:
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _snapshot_price(entry: object) -> int | None:
    if not isinstance(entry, dict):
        return None
    value = entry.get("price")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _snapshot_sold_out(entry: object) -> bool | None:
    if not isinstance(entry, dict):
        return None
    value = entry.get("sold_out")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "sold", "sold_out"}:
            return True
        if lowered in {"0", "false", "no", "onsale", "in_stock"}:
            return False
    return None


def _should_emit_price_drop_event(
    session: Session,
    listing_id: int,
    source: str,
    previous_price: int,
    new_price: int,
    now: datetime,
) -> bool:
    if previous_price <= 0 or new_price >= previous_price:
        return False

    min_drop_ratio = MIN_PRICE_DROP_RATIO_BY_SOURCE.get(source, 0.0)
    drop_ratio = (previous_price - new_price) / float(previous_price)
    if drop_ratio < min_drop_ratio:
        return False

    last_drop_at = session.scalar(
        select(ListingEvent.created_at)
        .where(ListingEvent.listing_id == listing_id, ListingEvent.event_type == "PRICE_DROP")
        .order_by(desc(ListingEvent.created_at))
        .limit(1)
    )
    if last_drop_at is None:
        return True
    if last_drop_at.tzinfo is None:
        last_drop_at = last_drop_at.replace(tzinfo=timezone.utc)
    return now - last_drop_at >= PRICE_DROP_EVENT_COOLDOWN
