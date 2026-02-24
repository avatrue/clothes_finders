from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(slots=True)
class ScrapedItem:
    external_id: str
    title: str
    price: int | None
    currency: str
    url: str
    image_url: str | None
    listed_at: datetime | None
    raw: dict
    sold_out: bool | None = None


class MarketAgent(Protocol):
    source: str

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        ...
