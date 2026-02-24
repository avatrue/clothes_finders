from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Listing


@dataclass(slots=True)
class QAReport:
    checks: list[str]


class QATeam:
    """Lightweight QA checks for crawl data sanity."""

    def run(self, session: Session) -> QAReport:
        checks: list[str] = []

        missing_url = session.scalar(select(func.count()).select_from(Listing).where(Listing.item_url == "")) or 0
        negative_price = session.scalar(select(func.count()).select_from(Listing).where(Listing.last_price < 0)) or 0
        empty_title = session.scalar(select(func.count()).select_from(Listing).where(Listing.title == "")) or 0

        checks.append(f"missing_url={missing_url}")
        checks.append(f"negative_price={negative_price}")
        checks.append(f"empty_title={empty_title}")

        return QAReport(checks=checks)
