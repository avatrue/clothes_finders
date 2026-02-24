from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    env_file = Path(path)
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


@dataclass(slots=True)
class Settings:
    app_host: str
    app_port: int
    db_path: Path
    poll_interval_minutes: int
    request_timeout_seconds: int
    max_items_per_watch: int
    bunjang_recent_hours: int
    display_timezone: str
    kakao_rest_api_key: str
    kakao_redirect_uri: str


    @classmethod
    def load(cls) -> "Settings":
        db_path = Path(os.getenv("DB_PATH", "./data/monitor.db")).expanduser()
        return cls(
            app_host=os.getenv("APP_HOST", "127.0.0.1"),
            app_port=int(os.getenv("APP_PORT", "8000")),
            db_path=db_path,
            poll_interval_minutes=int(os.getenv("POLL_INTERVAL_MINUTES", "20")),
            request_timeout_seconds=int(os.getenv("REQUEST_TIMEOUT_SECONDS", "20")),
            max_items_per_watch=int(os.getenv("MAX_ITEMS_PER_WATCH", "80")),
            bunjang_recent_hours=int(os.getenv("BUNJANG_RECENT_HOURS", "3")),
            display_timezone=os.getenv("DISPLAY_TIMEZONE", "Asia/Seoul"),
            kakao_rest_api_key=os.getenv("KAKAO_REST_API_KEY", ""),
            kakao_redirect_uri=os.getenv("KAKAO_REDIRECT_URI", "http://127.0.0.1:8000/kakao/callback"),
        )


settings = Settings.load()
