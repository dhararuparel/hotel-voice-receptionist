"""SQLAlchemy database configuration, pragmas, and initialization."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for ORM models."""


def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def configure_sqlite_pragmas(target_engine: Engine) -> None:
    """Enable foreign keys and busy timeout for SQLite connections."""
    if target_engine.dialect.name != "sqlite":
        return
    if not event.contains(target_engine, "connect", _set_sqlite_pragma):
        event.listen(target_engine, "connect", _set_sqlite_pragma)


def _build_engine(database_url: str) -> Engine:
    connect_args = (
        {"check_same_thread": False, "timeout": 15}
        if database_url.startswith("sqlite")
        else {}
    )
    created_engine = create_engine(database_url, connect_args=connect_args)
    configure_sqlite_pragmas(created_engine)
    return created_engine


settings = get_settings()
engine = _build_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(target_engine: Engine | None = None, *, seed: bool = True) -> None:
    """Create database tables, verify connectivity, and optionally seed rooms."""
    # Ensure all ORM models are imported before creating metadata.
    import app.models  # noqa: F401
    from app.database.seed import seed_rooms

    active_engine = target_engine or engine
    configure_sqlite_pragmas(active_engine)
    Base.metadata.create_all(bind=active_engine)
    with active_engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    if seed:
        session_factory = sessionmaker(
            autocommit=False, autoflush=False, bind=active_engine
        )
        with session_factory() as db:
            seed_rooms(db)
