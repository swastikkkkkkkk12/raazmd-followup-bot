"""LLM health: availability check, down/recovered events, the demo kill switch.

"Down" is stored in the database, not in memory: an unresolved SystemEvent(llm_down)
means the LLM is down. llm_recovered resolves it. While down (or killed), every flag
the bot creates gets source "rules_only".
"""

import logging
import threading

import httpx
from sqlmodel import Session, select

from app import scheduler
from app.bot import llm
from app.db import engine
from app.models import SystemEvent

log = logging.getLogger(__name__)
TAGS_TIMEOUT = 5.0

_killed = False  # demo kill switch; in memory, resets on restart


def kill_switch_on() -> bool:
    return _killed


def set_kill_switch(on: bool) -> None:
    global _killed
    _killed = on


def _open_down_events(session: Session) -> list[SystemEvent]:
    return session.exec(
        select(SystemEvent).where(SystemEvent.kind == "llm_down", SystemEvent.resolved == False)  # noqa: E712
    ).all()


def record_llm(session: Session, ok: bool, detail: str = "") -> None:
    """Write llm_down on the first failure and llm_recovered on the first success after it."""
    down = _open_down_events(session)
    at = scheduler.now()
    if not ok and not down:
        session.add(SystemEvent(kind="llm_down", detail=detail or "llm unavailable", created_at=at))
    elif ok and down:
        for ev in down:
            ev.resolved = True
            session.add(ev)
        session.add(SystemEvent(kind="llm_recovered", detail=detail or "llm answering again",
                                created_at=at, resolved=True))
    session.commit()


def llm_ok(session: Session) -> bool:
    """GET {OLLAMA_URL}/api/tags and check the model is pulled. Records down/recovered."""
    if not llm.enabled():
        return False
    if kill_switch_on():
        record_llm(session, False, "kill switch on")
        return False
    want = llm.model()
    try:
        with llm.client(TAGS_TIMEOUT) as c:
            r = c.get("/api/tags")
            r.raise_for_status()
            models = r.json().get("models", [])
        names = {m.get("name") for m in models} | {m.get("model") for m in models}
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        record_llm(session, False, f"ollama unreachable at {llm.base_url()}: {type(e).__name__}")
        return False
    if want not in names and f"{want}:latest" not in names:
        record_llm(session, False, f"model {want} not found in ollama (run: ollama pull {want})")
        return False
    record_llm(session, True, f"ollama ok, model {want}")
    return True


def llm_degraded(session: Session) -> bool:
    """LLM is enabled but killed or down: flags made now are rules_only."""
    return llm.enabled() and (kill_switch_on() or bool(_open_down_events(session)))


def llm_status(session: Session) -> str:
    if not llm.enabled():
        return "not_enabled"
    return "down" if llm_degraded(session) else "ok"


def warm_up() -> None:
    """Check Ollama, then make one dummy classify call so the model is loaded."""
    with Session(engine) as session:
        if not llm_ok(session):
            return
    try:
        llm.classify("hello", timeout=llm.WARM_TIMEOUT)
    except llm.LLMUnavailable as e:
        log.warning("LLM warm-up failed: %s", e)


def start_warm_up() -> threading.Thread | None:
    """Run warm_up in a daemon thread so startup (and shutdown) never wait on it."""
    if not llm.enabled():
        return None
    t = threading.Thread(target=warm_up, name="llm-warm-up", daemon=True)
    t.start()
    return t
