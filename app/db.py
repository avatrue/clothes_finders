from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models import Base


def _sqlite_url() -> str:
    db_path = Path(settings.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path}"


engine = create_engine(
    _sqlite_url(),
    connect_args={"check_same_thread": False},
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    _run_migrations()


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _run_migrations() -> None:
    with engine.begin() as conn:
        watch_columns = {
            str(row[1])
            for row in conn.execute(text("PRAGMA table_info('watches')")).fetchall()
        }
        if "poll_interval_minutes" not in watch_columns:
            conn.execute(
                text(
                    "ALTER TABLE watches "
                    "ADD COLUMN poll_interval_minutes INTEGER NOT NULL DEFAULT 20"
                )
            )

        listing_columns = {
            str(row[1])
            for row in conn.execute(text("PRAGMA table_info('listings')")).fetchall()
        }
        if "is_sold_out" not in listing_columns:
            conn.execute(
                text(
                    "ALTER TABLE listings "
                    "ADD COLUMN is_sold_out BOOLEAN NOT NULL DEFAULT 0"
                )
            )
