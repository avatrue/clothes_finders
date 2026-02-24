from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import CrawlRun, Listing, ListingEvent
from app.services.settings_store import get_setting, set_setting


KAKAO_AUTHORIZE_URL = "https://kauth.kakao.com/oauth/authorize"
KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
KAKAO_SEND_MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"

SETTING_REFRESH_TOKEN = "kakao_refresh_token"
SETTING_ACCESS_TOKEN = "kakao_access_token"
SETTING_ACCESS_TOKEN_EXPIRES_AT = "kakao_access_token_expires_at"
SETTING_CONNECTED_AT = "kakao_connected_at"
SETTING_LAST_NOTIFIED_EVENT_ID = "kakao_last_notified_event_id"
SETTING_LAST_SENT_AT = "kakao_last_sent_at"
SETTING_LAST_ERROR = "kakao_last_error"
SETTING_ENABLED_SOURCES = "kakao_enabled_sources"
SETTING_LAST_HEALTHCHECK_SLOT = "kakao_last_healthcheck_slot"
HEALTHCHECK_HOURS = (9, 21)
KAKAO_MAX_FETCH_EVENTS = 1000
KAKAO_MESSAGE_LIMIT = 950
KAKAO_MESSAGE_BODY_LIMIT = 760


@dataclass(slots=True)
class KakaoSendResult:
    sent: bool
    message: str
    event_count: int = 0


class KakaoNotifier:
    def __init__(
        self,
        rest_api_key: str,
        redirect_uri: str,
        timezone_name: str,
        available_sources: list[str],
        default_enabled_sources: list[str] | None = None,
    ) -> None:
        self.rest_api_key = rest_api_key.strip()
        self.redirect_uri = redirect_uri.strip()
        self.timezone_name = timezone_name
        self.available_sources = list(dict.fromkeys(available_sources))
        selected_defaults = default_enabled_sources if default_enabled_sources is not None else available_sources
        self.default_enabled_sources = [
            source for source in selected_defaults if source in self.available_sources
        ] or list(self.available_sources)
        self.enabled = bool(self.rest_api_key and self.redirect_uri)

    def authorize_url(self) -> str:
        if not self.enabled:
            raise RuntimeError("Kakao notifier is not configured")

        params = {
            "client_id": self.rest_api_key,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "talk_message",
        }
        return f"{KAKAO_AUTHORIZE_URL}?{urlencode(params)}"

    def connect_with_code(self, session: Session, code: str) -> None:
        if not self.enabled:
            raise RuntimeError("Kakao notifier is not configured")

        payload = self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": self.rest_api_key,
                "redirect_uri": self.redirect_uri,
                "code": code,
            }
        )
        access_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token") or get_setting(session, SETTING_REFRESH_TOKEN)
        expires_in = int(payload.get("expires_in", 0))

        if not isinstance(access_token, str) or not access_token:
            raise RuntimeError(f"Kakao access token missing: {payload}")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise RuntimeError(
                "Kakao refresh token missing. Reconnect with talk_message consent and check app settings."
            )

        self._save_token_payload(session, access_token, refresh_token, expires_in)
        set_setting(session, SETTING_CONNECTED_AT, datetime.now(timezone.utc).isoformat())
        set_setting(session, SETTING_LAST_ERROR, "")

        if get_setting(session, SETTING_LAST_NOTIFIED_EVENT_ID) is None:
            current_max = session.scalar(select(func.max(ListingEvent.id))) or 0
            set_setting(session, SETTING_LAST_NOTIFIED_EVENT_ID, str(int(current_max)))

    def status(self, session: Session) -> dict:
        refresh_token = get_setting(session, SETTING_REFRESH_TOKEN)
        enabled_sources = self.get_enabled_sources(session)
        return {
            "enabled": self.enabled,
            "connected": bool(refresh_token),
            "redirect_uri": self.redirect_uri,
            "last_sent_at": get_setting(session, SETTING_LAST_SENT_AT),
            "last_error": get_setting(session, SETTING_LAST_ERROR),
            "available_sources": list(self.available_sources),
            "enabled_sources": enabled_sources,
        }

    def send_unsent_digest(self, session: Session) -> KakaoSendResult:
        if not self.enabled:
            return KakaoSendResult(sent=False, message="카카오 설정이 비어 있습니다.")

        refresh_token = get_setting(session, SETTING_REFRESH_TOKEN)
        if not refresh_token:
            return KakaoSendResult(sent=False, message="카카오 연결이 필요합니다.")

        enabled_sources = self.get_enabled_sources(session)
        if not enabled_sources:
            return KakaoSendResult(sent=False, message="카카오 발송 대상 소스가 선택되지 않았습니다.")

        last_notified_raw = get_setting(session, SETTING_LAST_NOTIFIED_EVENT_ID) or "0"
        try:
            last_notified_id = int(last_notified_raw)
        except ValueError:
            last_notified_id = 0

        rows = session.execute(
            select(ListingEvent, Listing)
            .join(Listing, Listing.id == ListingEvent.listing_id)
            .where(ListingEvent.id > last_notified_id)
            .where(ListingEvent.source.in_(enabled_sources))
            .order_by(ListingEvent.id.asc())
            .limit(KAKAO_MAX_FETCH_EVENTS)
        ).all()
        if not rows:
            healthcheck_slot = self._due_healthcheck_slot(session)
            if healthcheck_slot is None:
                return KakaoSendResult(sent=False, message="보낼 새 업데이트가 없습니다.", event_count=0)

            try:
                access_token = self._get_valid_access_token(session, refresh_token)
                text, link_url = self._build_healthcheck_message(session, enabled_sources, healthcheck_slot)
                self._send_text_message(access_token=access_token, text=text, link_url=link_url)
            except Exception as exc:
                set_setting(session, SETTING_LAST_ERROR, str(exc)[:1000])
                return KakaoSendResult(sent=False, message=f"카카오 발송 실패: {exc}", event_count=0)

            set_setting(session, SETTING_LAST_HEALTHCHECK_SLOT, healthcheck_slot)
            set_setting(session, SETTING_LAST_SENT_AT, datetime.now(timezone.utc).isoformat())
            set_setting(session, SETTING_LAST_ERROR, "")
            return KakaoSendResult(sent=True, message="카카오 헬스체크 전송 완료", event_count=0)

        try:
            access_token = self._get_valid_access_token(session, refresh_token)
            messages, link_url = self._build_summary_messages(rows)
            for text in messages:
                self._send_text_message(access_token=access_token, text=text, link_url=link_url)
        except Exception as exc:
            set_setting(session, SETTING_LAST_ERROR, str(exc)[:1000])
            return KakaoSendResult(sent=False, message=f"카카오 발송 실패: {exc}", event_count=len(rows))

        max_event_id = max(event.id for event, _ in rows)
        set_setting(session, SETTING_LAST_NOTIFIED_EVENT_ID, str(int(max_event_id)))
        set_setting(session, SETTING_LAST_SENT_AT, datetime.now(timezone.utc).isoformat())
        set_setting(session, SETTING_LAST_ERROR, "")
        return KakaoSendResult(
            sent=True,
            message=f"카카오 알림 전송 완료 ({len(messages)}개 메시지)",
            event_count=len(rows),
        )

    def get_enabled_sources(self, session: Session) -> list[str]:
        if not self.available_sources:
            return []

        raw = get_setting(session, SETTING_ENABLED_SOURCES)
        if raw is None:
            return self.set_enabled_sources(session, self.default_enabled_sources)

        selected = [part.strip() for part in raw.split(",") if part.strip()]
        normalized = [source for source in self.available_sources if source in selected]
        if normalized:
            return normalized

        return self.set_enabled_sources(session, self.default_enabled_sources)

    def set_enabled_sources(self, session: Session, sources: list[str]) -> list[str]:
        normalized = [source for source in self.available_sources if source in set(sources)]
        set_setting(session, SETTING_ENABLED_SOURCES, ",".join(normalized))
        return normalized

    def _build_summary_messages(self, rows: list[tuple[ListingEvent, Listing]]) -> tuple[list[str], str]:
        total = len(rows)
        new_count = sum(1 for event, _ in rows if event.event_type == "NEW")
        drop_count = sum(1 for event, _ in rows if event.event_type == "PRICE_DROP")
        sold_out_count = sum(1 for event, _ in rows if event.event_type == "SOLD_OUT")
        restock_count = sum(1 for event, _ in rows if event.event_type == "RESTOCK")

        source_totals: dict[str, int] = {}
        for event, _ in rows:
            source_totals[event.source] = source_totals.get(event.source, 0) + 1

        tz = _safe_timezone(self.timezone_name)
        now_local = datetime.now(timezone.utc).astimezone(tz).strftime("%m/%d %H:%M")

        header_line = f"[Clothes Finders] {now_local}"
        summary_line = (
            "업데이트 "
            f"{total}건 (NEW {new_count}, DROP {drop_count}, "
            f"SOLD {sold_out_count}, RESTOCK {restock_count})"
        )
        source_line = "소스: " + ", ".join(f"{k} {v}" for k, v in source_totals.items())

        new_rows = [(event, listing) for event, listing in rows if event.event_type == "NEW"]
        drop_rows = [(event, listing) for event, listing in rows if event.event_type == "PRICE_DROP"]

        body_lines: list[str] = []
        if new_rows:
            body_lines.append("NEW")
            for event, listing in new_rows:
                body_lines.append(_event_summary_line(event, listing))
        if drop_rows:
            if body_lines:
                body_lines.append("")
            body_lines.append("PRICE_DROP")
            for event, listing in drop_rows:
                body_lines.append(_event_summary_line(event, listing))
        if sold_out_count or restock_count:
            if body_lines:
                body_lines.append("")
            body_lines.append(f"상태 변화 요약: SOLD {sold_out_count} / RESTOCK {restock_count}")
        if not body_lines:
            body_lines.append("전송 대상 상세 항목이 없습니다.")

        chunks = _split_lines_by_length(body_lines, KAKAO_MESSAGE_BODY_LIMIT)
        total_chunks = len(chunks)
        messages: list[str] = []
        for idx, lines in enumerate(chunks, start=1):
            chunk_header = header_line if total_chunks == 1 else f"{header_line} ({idx}/{total_chunks})"
            text = "\n".join([chunk_header, summary_line, source_line, "", *lines]).strip()
            if len(text) > KAKAO_MESSAGE_LIMIT:
                text = text[: KAKAO_MESSAGE_LIMIT - 3].rstrip() + "..."
            messages.append(text)

        latest_link = rows[-1][1].item_url if rows else "http://127.0.0.1:8000/"
        return messages, latest_link

    def _due_healthcheck_slot(self, session: Session) -> str | None:
        tz = _safe_timezone(self.timezone_name)
        now_local = datetime.now(timezone.utc).astimezone(tz)
        today = now_local.date().isoformat()
        due_slots = [f"{today}#{hour:02d}" for hour in HEALTHCHECK_HOURS if now_local.hour >= hour]
        if not due_slots:
            return None

        latest_due_slot = due_slots[-1]
        last_sent_slot = get_setting(session, SETTING_LAST_HEALTHCHECK_SLOT) or ""
        if last_sent_slot == latest_due_slot:
            return None
        return latest_due_slot

    def _build_healthcheck_message(
        self,
        session: Session,
        enabled_sources: list[str],
        slot_key: str,
    ) -> tuple[str, str]:
        tz = _safe_timezone(self.timezone_name)
        now_local = datetime.now(timezone.utc).astimezone(tz)
        local_now_text = now_local.strftime("%m/%d %H:%M")
        slot_hour = slot_key.split("#", 1)[1] if "#" in slot_key else "--"

        run = session.scalar(select(CrawlRun).order_by(desc(CrawlRun.id)).limit(1))
        if run is not None:
            run_started = run.started_at
            if run_started.tzinfo is None:
                run_started = run_started.replace(tzinfo=timezone.utc)
            run_text = f"{run_started.astimezone(tz).strftime('%m/%d %H:%M')} · {run.source} · {run.status.upper()}"
        else:
            run_text = "-"

        lines = [
            f"[Clothes Finders] {local_now_text}",
            f"헬스체크 {slot_hour}:00 · 정상 동작",
            "새 이벤트 없음",
            f"활성 소스: {', '.join(enabled_sources) if enabled_sources else '-'}",
            f"최근 크롤링: {run_text}",
            "대시보드: http://127.0.0.1:8000/",
        ]
        text = "\n".join(lines).strip()
        if len(text) > KAKAO_MESSAGE_LIMIT:
            text = text[: KAKAO_MESSAGE_LIMIT - 3].rstrip() + "..."
        return text, "http://127.0.0.1:8000/"

    def _get_valid_access_token(self, session: Session, refresh_token: str) -> str:
        cached = get_setting(session, SETTING_ACCESS_TOKEN)
        expires_raw = get_setting(session, SETTING_ACCESS_TOKEN_EXPIRES_AT)
        if cached and expires_raw:
            try:
                expires_at = datetime.fromisoformat(expires_raw)
            except ValueError:
                expires_at = None
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at is not None and expires_at > datetime.now(timezone.utc) + timedelta(minutes=2):
                return cached

        refreshed = self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.rest_api_key,
                "refresh_token": refresh_token,
            }
        )
        access_token = refreshed.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise RuntimeError(f"Failed to refresh Kakao token: {refreshed}")

        next_refresh = refreshed.get("refresh_token")
        if isinstance(next_refresh, str) and next_refresh:
            refresh_token = next_refresh

        expires_in = int(refreshed.get("expires_in", 0))
        self._save_token_payload(session, access_token, refresh_token, expires_in)
        return access_token

    def _save_token_payload(self, session: Session, access_token: str, refresh_token: str, expires_in: int) -> None:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(0, expires_in))
        set_setting(session, SETTING_ACCESS_TOKEN, access_token)
        set_setting(session, SETTING_REFRESH_TOKEN, refresh_token)
        set_setting(session, SETTING_ACCESS_TOKEN_EXPIRES_AT, expires_at.isoformat())

    def _send_text_message(self, access_token: str, text: str, link_url: str) -> None:
        template = {
            "object_type": "text",
            "text": text,
            "link": {"web_url": link_url, "mobile_web_url": link_url},
            "button_title": "내용 보기",
        }
        payload = self._post_form(
            KAKAO_SEND_MEMO_URL,
            {"template_object": json.dumps(template, ensure_ascii=False)},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if payload.get("result_code") != 0:
            raise RuntimeError(f"Kakao send failed: {payload}")

    def _token_request(self, payload: dict[str, str]) -> dict:
        return self._post_form(KAKAO_TOKEN_URL, payload)

    def _post_form(self, url: str, payload: dict[str, str], headers: dict[str, str] | None = None) -> dict:
        data = urlencode(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"}
        if headers:
            req_headers.update(headers)
        req = Request(url=url, data=data, headers=req_headers, method="POST")
        try:
            with urlopen(req, timeout=settings.request_timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Kakao HTTP {exc.code}: {raw[:280]}") from exc
        except URLError as exc:
            raise RuntimeError(f"Kakao network error: {exc}") from exc

        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Kakao non-JSON response: {raw[:280]}") from exc


def _trim_text(value: str, limit: int) -> str:
    text = value.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _event_summary_line(event: ListingEvent, listing: Listing) -> str:
    prefix = _event_prefix(event.event_type)
    title = _trim_text(listing.title, 42)
    return f"- {prefix} [{event.source}] {title} | {_event_price_text(event, listing)}"


def _event_price_text(event: ListingEvent, listing: Listing) -> str:
    if event.event_type == "PRICE_DROP":
        ratio_text = ""
        if (
            event.old_price is not None
            and event.new_price is not None
            and event.old_price > 0
            and event.new_price < event.old_price
        ):
            ratio = ((event.old_price - event.new_price) / float(event.old_price)) * 100.0
            ratio_text = f" (-{ratio:.1f}%)"
        return f"{_fmt_price(event.old_price)}→{_fmt_price(event.new_price)} {listing.currency}{ratio_text}"
    if event.event_type == "SOLD_OUT":
        return f"품절 · {_fmt_price(listing.last_price)} {listing.currency}"
    if event.event_type == "RESTOCK":
        return f"재입고 · {_fmt_price(listing.last_price)} {listing.currency}"
    return f"{_fmt_price(event.new_price if event.new_price is not None else listing.last_price)} {listing.currency}"


def _fmt_price(price: int | None) -> str:
    if price is None:
        return "-"
    return f"{price:,}"


def _event_prefix(event_type: str) -> str:
    if event_type == "NEW":
        return "NEW"
    if event_type == "PRICE_DROP":
        return "DROP"
    if event_type == "SOLD_OUT":
        return "SOLD"
    if event_type == "RESTOCK":
        return "RESTOCK"
    return event_type


def _safe_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("Asia/Seoul")


def _split_lines_by_length(lines: list[str], max_chars: int) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line)
        projected = current_len + line_len + (1 if current else 0)
        if current and projected > max_chars:
            chunks.append(current)
            current = [line]
            current_len = line_len
            continue
        current.append(line)
        current_len = projected if current_len else line_len

    if current:
        chunks.append(current)
    return chunks
