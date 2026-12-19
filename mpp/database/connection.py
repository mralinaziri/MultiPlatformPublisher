from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker


class Database:
    """SQLite with WAL, foreign keys and a busy timeout on every connection."""

    def __init__(self, url: str, echo: bool = False) -> None:
        self.url = url
        engine_kwargs: dict = {
            "echo": echo,
            "future": True,
            "connect_args": {"check_same_thread": False} if url.startswith("sqlite") else {},
        }
        # File-backed SQLite pools are bounded (at most 10 connections): the
        # engine is one asyncio loop, and short bursts of helper threads still
        # fit. A 2 MiB page cache per connection keeps the total under 20 MB on
        # a 512 MB host.
        if url.startswith("sqlite") and ":memory:" not in url:
            engine_kwargs.update(pool_size=4, max_overflow=6, pool_timeout=30)
        self.engine: Engine = create_engine(url, **engine_kwargs)
        self._install_pragmas()
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def _install_pragmas(self) -> None:
        if not self.url.startswith("sqlite"):
            return

        @event.listens_for(self.engine, "connect")
        def _set_pragma(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=10000")
            # 2 MiB per connection (negative = KiB): explicit and bounded on
            # a small panel.
            cursor.execute("PRAGMA cache_size=-2048")
            cursor.execute("PRAGMA temp_store=FILE")
            cursor.close()

    def init(self) -> None:
        from .migrations import (
            backup_before_migration,
            initialize,
            pending_versions,
        )

        # Never rewrite a schema without a recoverable copy of the data first.
        # A failed backup raises and stops the migration, by design.
        if self.url.startswith("sqlite") and pending_versions(self.engine):
            backup_before_migration(self.engine)
        initialize(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self._session_factory() as session:
            yield session

    def dispose(self) -> None:
        self.engine.dispose()
