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


import httpx  # noqa: E402

from app import health, sender  # noqa: E402
from app.api import kpis  # noqa: E402
from app.bot import llm  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_ollama(monkeypatch):
    """No test may reach a real Ollama: every HTTP call goes to this guard unless a
    test installs its own mock, and the test fails if the guard was ever hit."""
    hits = []

    def guard(request):
        hits.append(str(request.url))
        return httpx.Response(599, json={"error": "network blocked in tests"})

    monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(guard))
    monkeypatch.setenv("OLLAMA_URL", "http://ollama.test:11434")
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    health.set_kill_switch(False)
    health.reset_llm_check_timer()
    sender.set_fail_switch(False)
    kpis.clear_cache()
    yield
    health.set_kill_switch(False)
    sender.set_fail_switch(False)
    assert not hits, f"test made a real HTTP call: {hits}"
