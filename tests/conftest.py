import os

os.environ.setdefault("DATABASE_URL", "sqlite://")  # in-memory unless `make check` gives a temp file
os.environ["LLM_PROVIDER"] = "none"  # Phase 2: rules only

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.db import engine, reset_db
from app.main import app


@pytest.fixture
def session():
    reset_db()
    with Session(engine) as s:
        yield s


@pytest.fixture
def client(session):
    with TestClient(app) as c:
        yield c


from datetime import datetime  # noqa: E402

from app import scheduler  # noqa: E402
from app.seed import seed  # noqa: E402

NOON = datetime(2026, 12, 4, 12, 0)


@pytest.fixture
def clock(monkeypatch):
    """Pin scheduler.now(); call clock(datetime) to move it."""
    state = {"now": NOON}
    monkeypatch.setattr(scheduler, "now", lambda: state["now"])

    def set_now(dt):
        state["now"] = dt

    return set_now


@pytest.fixture
def seeded(session, clock):
    seed(session, now=NOON)
    return session
