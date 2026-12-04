import os

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./raaz.db")

_kwargs = {"connect_args": {"check_same_thread": False}}
if DATABASE_URL in ("sqlite://", "sqlite:///:memory:"):
    _kwargs["poolclass"] = StaticPool  # one shared in-memory DB (tests)

engine = create_engine(DATABASE_URL, **_kwargs)


def init_db() -> None:
    from app import models  # noqa: F401  registers the tables

    SQLModel.metadata.create_all(engine)


def reset_db() -> None:
    from app import models  # noqa: F401

    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session
