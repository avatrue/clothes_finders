from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from math import ceil
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, desc, func, select
from sqlalchemy.orm import Session

from app.agents import default_agents
from app.config import settings
from app.db import SessionLocal, get_session, init_db
from app.models import CrawlRun, Listing, ListingEvent, ListingPriceHistory, Watch, WatchState
from app.services.bootstrap import ensure_default_watches
from app.services.coordinator import MarketCoordinator
from app.services.kakao import KakaoNotifier
from app.services.qa import QATeam
from app.services.scheduler import CrawlScheduler


app = FastAPI(title="Clothes Finders Monitor")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

PER_SOURCE_PAGE_SIZE = 10


@app.on_event("startup")
def on_startup() -> None:
    init_db()

    with SessionLocal() as session:
        ensure_default_watches(session)

    agents = default_agents()
    all_sources = sorted(agents.keys())
    default_kakao_sources = [source for source in all_sources if source != "bunjang"]

    coordinator = MarketCoordinator(agents=agents, max_items_per_watch=settings.max_items_per_watch)
    qa_team = QATeam()
    kakao_notifier = KakaoNotifier(
        rest_api_key=settings.kakao_rest_api_key,
        redirect_uri=settings.kakao_redirect_uri,
        timezone_name=settings.display_timezone,
        available_sources=all_sources,
        default_enabled_sources=default_kakao_sources,
    )

    def on_cycle_complete(_started_at: datetime, _finished_at: datetime) -> None:
        with SessionLocal() as session:
            kakao_notifier.send_unsent_digest(session)
            session.commit()

    scheduler = CrawlScheduler(
        coordinator=coordinator,
        poll_interval_minutes=settings.poll_interval_minutes,
        on_cycle_complete=on_cycle_complete,
    )

    app.state.agents = agents
    app.state.coordinator = coordinator
    app.state.qa_team = qa_team
    app.state.kakao_notifier = kakao_notifier
    app.state.crawl_scheduler = scheduler

    scheduler.start()


@app.on_event("shutdown")
def on_shutdown() -> None:
    scheduler: CrawlScheduler = app.state.crawl_scheduler
    scheduler.shutdown()


@app.get("/")
def dashboard(request: Request, session: Session = Depends(get_session)):
    display_tz = _display_tz()
    now_utc = datetime.now(timezone.utc)

    all_sources = sorted(app.state.agents.keys())
    selected_sources = [source for source in request.query_params.getlist("source") if source in all_sources]
    if not selected_sources:
        selected_sources = all_sources

    watches = session.scalars(select(Watch).order_by(Watch.source, Watch.id)).all()

    source_event_counts: dict[str, dict[str, int]] = {
        source: {"new": 0, "price_drop": 0, "sold_change": 0, "sold_current": 0, "total": 0}
        for source in all_sources
    }
    count_rows = session.execute(
        select(ListingEvent.source, ListingEvent.event_type, func.count())
        .group_by(ListingEvent.source, ListingEvent.event_type)
    ).all()
    for source, event_type, count in count_rows:
        if source not in source_event_counts:
            continue
        source_event_counts[source]["total"] += int(count)
        if event_type == "NEW":
            source_event_counts[source]["new"] += int(count)
        elif event_type == "PRICE_DROP":
            source_event_counts[source]["price_drop"] += int(count)
        elif event_type in {"SOLD_OUT", "RESTOCK"}:
            source_event_counts[source]["sold_change"] += int(count)

    sold_rows = session.execute(
        select(Listing.source, func.count())
        .where(Listing.is_sold_out.is_(True))
        .group_by(Listing.source)
    ).all()
    for source, count in sold_rows:
        if source in source_event_counts:
            source_event_counts[source]["sold_current"] = int(count)

    events_rows = session.execute(
        select(ListingEvent, Listing, Watch)
        .join(Listing, Listing.id == ListingEvent.listing_id)
        .join(Watch, Watch.id == ListingEvent.watch_id)
        .where(ListingEvent.source.in_(selected_sources))
        .order_by(desc(func.coalesce(Listing.listed_at, ListingEvent.created_at)), desc(ListingEvent.created_at))
        .limit(2000)
    ).all()

    latest_runs = session.scalars(
        select(CrawlRun).where(CrawlRun.source.in_(selected_sources)).order_by(desc(CrawlRun.started_at)).limit(80)
    ).all()
    watch_status_runs = session.scalars(select(CrawlRun).order_by(desc(CrawlRun.started_at)).limit(200)).all()

    latest_listings = session.scalars(
        select(Listing)
        .where(Listing.source.in_(selected_sources))
        .order_by(desc(func.coalesce(Listing.listed_at, Listing.last_seen_at)), desc(Listing.last_seen_at))
        .limit(200)
    ).all()

    new_event_rows = []
    price_drop_rows = []
    sold_change_rows = []
    new_events_by_source: dict[str, list[tuple[ListingEvent, Listing, Watch]]] = defaultdict(list)
    price_drop_by_source: dict[str, list[tuple[ListingEvent, Listing, Watch]]] = defaultdict(list)
    sold_change_by_source: dict[str, list[tuple[ListingEvent, Listing, Watch]]] = defaultdict(list)
    for event, listing, watch in events_rows:
        if event.event_type == "NEW":
            new_event_rows.append((event, listing, watch))
            new_events_by_source[event.source].append((event, listing, watch))
        elif event.event_type == "PRICE_DROP":
            price_drop_rows.append((event, listing, watch))
            price_drop_by_source[event.source].append((event, listing, watch))
        elif event.event_type in {"SOLD_OUT", "RESTOCK"}:
            sold_change_rows.append((event, listing, watch))
            sold_change_by_source[event.source].append((event, listing, watch))

    new_panels = []
    drop_panels = []
    sold_panels = []
    for source in selected_sources:
        source_new_rows = new_events_by_source.get(source, [])
        source_drop_rows = price_drop_by_source.get(source, [])
        source_sold_rows = sold_change_by_source.get(source, [])

        new_page_key = f"new_page_{source}"
        drop_page_key = f"drop_page_{source}"
        sold_page_key = f"sold_page_{source}"

        new_page = _safe_page(request.query_params.get(new_page_key), default=1)
        drop_page = _safe_page(request.query_params.get(drop_page_key), default=1)
        sold_page = _safe_page(request.query_params.get(sold_page_key), default=1)

        new_slice, new_page, new_total_pages, new_total = _paginate(source_new_rows, new_page, PER_SOURCE_PAGE_SIZE)
        drop_slice, drop_page, drop_total_pages, drop_total = _paginate(source_drop_rows, drop_page, PER_SOURCE_PAGE_SIZE)
        sold_slice, sold_page, sold_total_pages, sold_total = _paginate(source_sold_rows, sold_page, PER_SOURCE_PAGE_SIZE)

        new_panels.append(
            {
                "source": source,
                "rows": new_slice,
                "page": new_page,
                "total_pages": new_total_pages,
                "total_items": new_total,
                "prev_url": _build_query_url(request, {new_page_key: new_page - 1 if new_page > 1 else 1}),
                "next_url": _build_query_url(request, {new_page_key: new_page + 1 if new_page < new_total_pages else new_total_pages}),
                "has_prev": new_page > 1,
                "has_next": new_page < new_total_pages,
            }
        )
        drop_panels.append(
            {
                "source": source,
                "rows": drop_slice,
                "page": drop_page,
                "total_pages": drop_total_pages,
                "total_items": drop_total,
                "prev_url": _build_query_url(request, {drop_page_key: drop_page - 1 if drop_page > 1 else 1}),
                "next_url": _build_query_url(request, {drop_page_key: drop_page + 1 if drop_page < drop_total_pages else drop_total_pages}),
                "has_prev": drop_page > 1,
                "has_next": drop_page < drop_total_pages,
            }
        )
        sold_panels.append(
            {
                "source": source,
                "rows": sold_slice,
                "page": sold_page,
                "total_pages": sold_total_pages,
                "total_items": sold_total,
                "prev_url": _build_query_url(request, {sold_page_key: sold_page - 1 if sold_page > 1 else 1}),
                "next_url": _build_query_url(
                    request,
                    {sold_page_key: sold_page + 1 if sold_page < sold_total_pages else sold_total_pages},
                ),
                "has_prev": sold_page > 1,
                "has_next": sold_page < sold_total_pages,
            }
        )

    runs_by_watch: dict[int, CrawlRun] = {}
    for run in watch_status_runs:
        if run.watch_id not in runs_by_watch:
            runs_by_watch[run.watch_id] = run

    listings_by_source: dict[str, list[Listing]] = defaultdict(list)
    for listing in latest_listings:
        if len(listings_by_source[listing.source]) < 12:
            listings_by_source[listing.source].append(listing)

    qa_report = app.state.qa_team.run(session)
    kakao_status = app.state.kakao_notifier.status(session)
    session.commit()
    notice = request.query_params.get("notice", "").strip()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "watches": watches,
            "new_event_rows": new_event_rows,
            "price_drop_rows": price_drop_rows,
            "sold_change_rows": sold_change_rows,
            "new_panels": new_panels,
            "drop_panels": drop_panels,
            "sold_panels": sold_panels,
            "source_event_counts": source_event_counts,
            "latest_runs": latest_runs,
            "runs_by_watch": runs_by_watch,
            "listings_by_source": dict(listings_by_source),
            "scheduler_running": app.state.crawl_scheduler.state.running,
            "poll_interval_minutes": settings.poll_interval_minutes,
            "default_watch_interval_minutes": settings.poll_interval_minutes,
            "qa_checks": qa_report.checks,
            "now": now_utc,
            "display_timezone": settings.display_timezone,
            "fmt_dt": lambda value: _format_dt(value, display_tz),
            "fmt_rel": lambda value: _format_relative(value, now_utc, display_tz),
            "parse_iso": _parse_iso,
            "all_sources": all_sources,
            "selected_sources": selected_sources,
            "kakao_status": kakao_status,
            "notice": notice,
        },
    )


@app.post("/crawl/now")
async def crawl_now() -> RedirectResponse:
    scheduler: CrawlScheduler = app.state.crawl_scheduler
    await scheduler.run_cycle(force=True)
    return RedirectResponse(url="/", status_code=303)


@app.get("/kakao/connect")
def kakao_connect() -> RedirectResponse:
    notifier: KakaoNotifier = app.state.kakao_notifier
    if not notifier.enabled:
        raise HTTPException(status_code=400, detail="Kakao integration is not configured")
    return RedirectResponse(url=notifier.authorize_url(), status_code=302)


@app.get("/kakao/callback")
def kakao_callback(
    code: str | None = None,
    error: str | None = None,
    session: Session = Depends(get_session),
) -> RedirectResponse:
    notifier: KakaoNotifier = app.state.kakao_notifier
    if error:
        return RedirectResponse(url=f"/?notice={quote(f'카카오 인증 실패: {error}')}", status_code=303)
    if not code:
        return RedirectResponse(url=f"/?notice={quote('인가 코드가 없습니다.')}", status_code=303)

    try:
        notifier.connect_with_code(session, code)
        session.commit()
    except Exception as exc:
        session.rollback()
        return RedirectResponse(url=f"/?notice={quote(f'카카오 연결 실패: {exc}')}", status_code=303)
    return RedirectResponse(url=f"/?notice={quote('카카오 연결 완료. 다음 크롤링부터 자동 발송됩니다.')}", status_code=303)


@app.post("/notifications/kakao/send-now")
def kakao_send_now(session: Session = Depends(get_session)) -> RedirectResponse:
    notifier: KakaoNotifier = app.state.kakao_notifier
    result = notifier.send_unsent_digest(session)
    session.commit()
    notice = result.message if result.sent else f"전송 없음: {result.message}"
    return RedirectResponse(url=f"/?notice={quote(notice)}", status_code=303)


@app.post("/notifications/kakao/sources")
def kakao_update_sources(
    source: list[str] | None = Form(default=None),
    session: Session = Depends(get_session),
) -> RedirectResponse:
    notifier: KakaoNotifier = app.state.kakao_notifier
    selected = source or []
    notifier.set_enabled_sources(session, selected)
    session.commit()
    return RedirectResponse(url=f"/?notice={quote('카카오 발송 소스 설정을 저장했습니다.')}", status_code=303)


@app.post("/watches/create")
def create_watch(
    source: str = Form(...),
    name: str = Form(...),
    query: str = Form(...),
    search_url: str = Form(""),
    poll_interval_minutes: int = Form(settings.poll_interval_minutes),
    enabled: str | None = Form(None),
    session: Session = Depends(get_session),
) -> RedirectResponse:
    source = source.strip()
    if source not in app.state.agents:
        raise HTTPException(status_code=400, detail=f"Unknown source: {source}")

    watch = Watch(
        source=source,
        name=name.strip(),
        query=query.strip(),
        search_url=search_url.strip() or None,
        poll_interval_minutes=_safe_interval(poll_interval_minutes),
        enabled=enabled is not None,
    )
    session.add(watch)
    session.commit()
    return RedirectResponse(url="/", status_code=303)


@app.post("/watches/{watch_id}/update")
def update_watch(
    watch_id: int,
    name: str = Form(...),
    query: str = Form(...),
    search_url: str = Form(""),
    poll_interval_minutes: int = Form(settings.poll_interval_minutes),
    enabled: str | None = Form(None),
    session: Session = Depends(get_session),
) -> RedirectResponse:
    watch = session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(status_code=404, detail="Watch not found")

    previous_query = watch.query
    previous_search_url = watch.search_url or ""

    watch.name = name.strip()
    watch.query = query.strip()
    watch.search_url = search_url.strip() or None
    watch.poll_interval_minutes = _safe_interval(poll_interval_minutes)
    watch.enabled = enabled is not None
    watch.updated_at = datetime.now(timezone.utc)

    if previous_query != watch.query or previous_search_url != (watch.search_url or ""):
        session.execute(delete(ListingEvent).where(ListingEvent.watch_id == watch.id))
        session.execute(delete(ListingPriceHistory).where(ListingPriceHistory.watch_id == watch.id))
        session.execute(delete(Listing).where(Listing.watch_id == watch.id))
        session.execute(delete(CrawlRun).where(CrawlRun.watch_id == watch.id))
        session.execute(delete(WatchState).where(WatchState.watch_id == watch.id))

    session.commit()
    return RedirectResponse(url="/", status_code=303)


@app.post("/watches/{watch_id}/delete")
def delete_watch(watch_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    watch = session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(status_code=404, detail="Watch not found")

    session.delete(watch)
    session.commit()
    return RedirectResponse(url="/", status_code=303)


@app.post("/watches/{watch_id}/run")
def run_single_watch(watch_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    watch = session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(status_code=404, detail="Watch not found")

    app.state.coordinator.crawl_watch(session, watch)
    return RedirectResponse(url="/", status_code=303)


@app.get("/api/events")
def events_api(limit: int = 50, session: Session = Depends(get_session)) -> JSONResponse:
    limit = max(1, min(limit, 500))

    rows = session.execute(
        select(ListingEvent, Listing, Watch)
        .join(Listing, Listing.id == ListingEvent.listing_id)
        .join(Watch, Watch.id == ListingEvent.watch_id)
        .order_by(desc(func.coalesce(Listing.listed_at, ListingEvent.created_at)), desc(ListingEvent.created_at))
        .limit(limit)
    ).all()

    payload = []
    for event, listing, watch in rows:
        payload.append(
            {
                "event_type": event.event_type,
                "source": event.source,
                "watch_name": watch.name,
                "title": listing.title,
                "url": listing.item_url,
                "image_url": listing.image_url,
                "currency": listing.currency,
                "is_sold_out": listing.is_sold_out,
                "old_price": event.old_price,
                "new_price": event.new_price,
                "listed_at": listing.listed_at.isoformat() if listing.listed_at else None,
                "created_at": event.created_at.isoformat(),
            }
        )

    return JSONResponse(payload)


@app.get("/api/listings/{listing_id}/price-history")
def listing_price_history_api(
    listing_id: int,
    limit: int = 50,
    session: Session = Depends(get_session),
) -> JSONResponse:
    limit = max(1, min(limit, 500))

    listing = session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")

    rows = session.scalars(
        select(ListingPriceHistory)
        .where(ListingPriceHistory.listing_id == listing_id)
        .order_by(desc(ListingPriceHistory.captured_at))
        .limit(limit)
    ).all()
    payload = [
        {
            "listing_id": row.listing_id,
            "source": row.source,
            "previous_price": row.previous_price,
            "price": row.price,
            "captured_at": row.captured_at.isoformat(),
            "run_id": row.run_id,
        }
        for row in rows
    ]
    return JSONResponse(payload)


def _display_tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings.display_timezone)
    except Exception:
        return ZoneInfo("Asia/Seoul")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _to_local(dt: datetime | None, tz: ZoneInfo) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def _format_dt(dt: datetime | None, tz: ZoneInfo) -> str:
    local = _to_local(dt, tz)
    if local is None:
        return "-"
    return local.strftime("%Y-%m-%d %H:%M:%S")


def _format_relative(dt: datetime | None, now_utc: datetime, tz: ZoneInfo) -> str:
    local = _to_local(dt, tz)
    if local is None:
        return "-"
    now_local = _to_local(now_utc, tz)
    if now_local is None:
        return "-"
    delta = now_local - local
    total_seconds = int(delta.total_seconds())
    if total_seconds < 0:
        return "방금"
    if total_seconds < 60:
        return f"{total_seconds}초 전"
    if total_seconds < 3600:
        return f"{total_seconds // 60}분 전"
    if total_seconds < 86400:
        return f"{total_seconds // 3600}시간 전"
    return f"{total_seconds // 86400}일 전"


def _safe_page(raw: str | None, default: int = 1) -> int:
    if raw is None:
        return default
    try:
        page = int(raw)
    except ValueError:
        return default
    return max(page, 1)


def _safe_interval(value: int | str, fallback: int = 20) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = fallback
    return max(parsed, 1)


def _paginate(rows: list, page: int, page_size: int) -> tuple[list, int, int, int]:
    total = len(rows)
    total_pages = max(1, ceil(total / page_size)) if page_size > 0 else 1
    current = max(1, min(page, total_pages))
    start = (current - 1) * page_size
    return rows[start: start + page_size], current, total_pages, total


def _build_query_url(request: Request, overrides: dict[str, int | str | None]) -> str:
    pairs: list[tuple[str, str]] = []
    override_keys = set(overrides.keys())
    for key, value in request.query_params.multi_items():
        if key in override_keys:
            continue
        pairs.append((key, value))
    for key, value in overrides.items():
        if value is None:
            continue
        pairs.append((key, str(value)))
    query = urlencode(pairs, doseq=True)
    return f"/?{query}" if query else "/"
