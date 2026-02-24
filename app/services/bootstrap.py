from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import CrawlRun, Listing, ListingEvent, ListingPriceHistory, Watch, WatchState


DEFAULT_WATCHES = [
    {
        "source": "bunjang",
        "name": "번개장터 - 아워레가시",
        "query": "아워레가시",
        "search_url": "https://m.bunjang.co.kr/search/products?order=date&q=%EC%95%84%EC%9B%8C%EB%A0%88%EA%B0%80%EC%8B%9C",
        "poll_interval_minutes": 10,
    },
    {
        "source": "mercari",
        "name": "메루카리 - joone joonam",
        "query": "joone joonam",
        "search_url": "https://jp.mercari.com/search?keyword=joone%20joonam&sort=created_time&order=desc",
        "poll_interval_minutes": 10,
    },
    {
        "source": "mercari",
        "name": "메루카리 - oscar ouyang",
        "query": "oscar ouyang",
        "search_url": "https://jp.mercari.com/search?keyword=oscar%20ouyang",
        "poll_interval_minutes": 10,
    },
    {
        "source": "dover_london",
        "name": "Dover London - Oscar Ouyang",
        "query": "oscar ouyang",
        "search_url": "https://shop.doverstreetmarket.com/search?q=oscar%20ouyang",
        "poll_interval_minutes": 60,
    },
    {
        "source": "dover_ny",
        "name": "Dover New York - Oscar Ouyang",
        "query": "oscar ouyang",
        "search_url": "https://shop-us.doverstreetmarket.com/search?q=oscar%20ouyang",
        "poll_interval_minutes": 60,
    },
    {
        "source": "roadsign",
        "name": "Road Sign - Oscar Ouyang",
        "query": "oscar ouyang",
        "search_url": "https://road-sign.com/en-in/collections/oscar-ouyang",
        "poll_interval_minutes": 60,
    },
    {
        "source": "palette",
        "name": "Palette Art Alive - Oscar Ouyang",
        "query": "oscar ouyang",
        "search_url": "https://palette-art-alive.jp/ko/collections/oscar-ouyang",
        "poll_interval_minutes": 60,
    },
    {
        "source": "blendmarket",
        "name": "Blend Market - Oscar Ouyang",
        "query": "oscar ouyang",
        "search_url": "https://blendmarket.base.shop/categories/6604560",
        "poll_interval_minutes": 60,
    },
    {
        "source": "empty",
        "name": "EMPTY - 오스카 오우양",
        "query": "오스카 오우양",
        "search_url": "https://empty.seoul.kr/product/search.html?keyword=%EC%98%A4%EC%8A%A4%EC%B9%B4+%EC%98%A4%EC%9A%B0%EC%96%91",
        "poll_interval_minutes": 60,
    },
    {
        "source": "kind",
        "name": "Kind - joone joonam",
        "query": "joone joonam",
        "search_url": "https://shop.kind.co.jp/collections/vendors?q=joone%20joonam",
        "poll_interval_minutes": 60,
    },
]

DEPRECATED_SOURCES = {"secondstreet"}


def ensure_default_watches(session: Session) -> None:
    existing = session.scalars(select(Watch).order_by(Watch.id)).all()
    changed = _migrate_default_watches(existing, session)
    changed = _remove_deprecated_sources(session) or changed
    changed = _ensure_default_watch_rows(session) or changed
    if changed:
        session.commit()


def _migrate_default_watches(existing: list[Watch], session: Session) -> bool:
    changed = False
    migrated_watch_ids: set[int] = set()

    for watch in existing:
        if watch.poll_interval_minutes <= 0:
            watch.poll_interval_minutes = settings.poll_interval_minutes
            changed = True

        if watch.source != "bunjang":
            continue

        if watch.query == "바퀘라":
            watch.query = "아워레가시"
            changed = True
            migrated_watch_ids.add(watch.id)
        if watch.name.strip() == "번개장터 - 바퀘라":
            watch.name = "번개장터 - 아워레가시"
            changed = True
        if watch.search_url and "%EB%B0%94%ED%80%98%EB%9D%BC" in watch.search_url:
            watch.search_url = "https://m.bunjang.co.kr/search/products?order=date&q=%EC%95%84%EC%9B%8C%EB%A0%88%EA%B0%80%EC%8B%9C"
            changed = True

    for watch_id in migrated_watch_ids:
        session.execute(delete(ListingEvent).where(ListingEvent.watch_id == watch_id))
        session.execute(delete(ListingPriceHistory).where(ListingPriceHistory.watch_id == watch_id))
        session.execute(delete(Listing).where(Listing.watch_id == watch_id))
        session.execute(delete(CrawlRun).where(CrawlRun.watch_id == watch_id))
        session.execute(delete(WatchState).where(WatchState.watch_id == watch_id))
        changed = True

    return changed


def _remove_deprecated_sources(session: Session) -> bool:
    deprecated_watch_ids = session.scalars(
        select(Watch.id).where(Watch.source.in_(sorted(DEPRECATED_SOURCES)))
    ).all()
    if not deprecated_watch_ids:
        return False

    for watch_id in deprecated_watch_ids:
        session.execute(delete(ListingEvent).where(ListingEvent.watch_id == watch_id))
        session.execute(delete(ListingPriceHistory).where(ListingPriceHistory.watch_id == watch_id))
        session.execute(delete(Listing).where(Listing.watch_id == watch_id))
        session.execute(delete(CrawlRun).where(CrawlRun.watch_id == watch_id))
        session.execute(delete(WatchState).where(WatchState.watch_id == watch_id))
        session.execute(delete(Watch).where(Watch.id == watch_id))

    return True


def _ensure_default_watch_rows(session: Session) -> bool:
    existing_rows = session.scalars(select(Watch)).all()
    by_identity: dict[tuple[str, str, str], Watch] = {}
    for row in existing_rows:
        by_identity[_watch_identity(row.source, row.query, row.search_url)] = row

    changed = False
    for payload in DEFAULT_WATCHES:
        row = by_identity.get(_watch_identity(payload["source"], payload["query"], payload.get("search_url")))
        if row is None:
            session.add(Watch(**payload, enabled=True))
            changed = True
            continue

        if row.poll_interval_minutes <= 0:
            row.poll_interval_minutes = int(payload["poll_interval_minutes"])
            changed = True

    return changed


def _watch_identity(source: str, query: str, search_url: str | None) -> tuple[str, str, str]:
    return (
        source.strip().lower(),
        query.strip().lower(),
        (search_url or "").strip(),
    )
