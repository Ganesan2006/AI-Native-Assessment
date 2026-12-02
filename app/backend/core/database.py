"""SQLAlchemy 2 engine, session factory, Base, and readiness checks."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.backend.core.config import Settings


class Base(DeclarativeBase):
    pass


_ENGINE: Engine | None = None
_SESSION_FACTORY: sessionmaker[Session] | None = None


def init_engine(settings: Settings, pool_size: int = 12, max_overflow: int = 12) -> Engine:
    global _ENGINE, _SESSION_FACTORY
    if _ENGINE is None:
        _ENGINE = create_engine(
            settings.sqlalchemy_database_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            future=True,
        )
        _SESSION_FACTORY = sessionmaker(
            bind=_ENGINE,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            future=True,
        )
    return _ENGINE


def close_engine() -> None:
    global _ENGINE, _SESSION_FACTORY
    if _ENGINE is not None:
        _ENGINE.dispose()
        _ENGINE = None
        _SESSION_FACTORY = None


def get_engine(settings: Settings | None = None) -> Engine:
    if _ENGINE is not None:
        return _ENGINE
    if settings is None:
        raise RuntimeError("SQLAlchemy engine is not initialized.")
    return init_engine(settings)


@contextmanager
def get_session(settings: Settings | None = None) -> Iterator[Session]:
    global _SESSION_FACTORY
    if _SESSION_FACTORY is None:
        if settings is None:
            raise RuntimeError("SQLAlchemy session factory is not initialized.")
        init_engine(settings)
    assert _SESSION_FACTORY is not None
    session = _SESSION_FACTORY()
    try:
        yield session
    finally:
        session.close()


def check_database_ready(settings: Settings) -> bool:
    """Verify PostgreSQL connectivity and that Alembic schema tables exist."""
    try:
        with get_session(settings) as db:
            db.execute(text("SELECT 1"))
            has_alembic = db.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'alembic_version')"
                )
            ).scalar()
            if not has_alembic:
                return False
            ver = db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
            return bool(ver)
    except Exception:
        return False
