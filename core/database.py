"""
Database connection and session management.
SQLite with event sourcing pattern.
"""

from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

import config

engine = create_engine(
    config.DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,
)

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db():
    """Create all tables."""
    from core.models import Base
    Base.metadata.create_all(engine)


@contextmanager
def get_session() -> Session:
    """Thread-safe session context manager."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
