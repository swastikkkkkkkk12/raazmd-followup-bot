"""LLM health: availability check, down/recovered events, the demo kill switch.

"Down" is stored in the database, not in memory: an unresolved SystemEvent(llm_down)
means the LLM is down. llm_recovered resolves it. While down (or killed), every flag
the bot creates gets source "rules_only".
"""

import logging
import threading
import time

import httpx
from sqlmodel import Session, select

from app import scheduler, sender
from app.bot import llm
from app.db import engine
from app.models import Patient, SystemEvent

log = logging.getLogger(__name__)
TAGS_TIMEOUT = 5.0

_killed = False  # demo kill switch; in memory, resets on restart
LLM_CHECK_EVERY = 10.0  # seconds between live Ollama checks from /api/health
_last_llm_check = 0.0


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


def refresh_llm(session: Session) -> None:
    """Re-check Ollama at most every LLM_CHECK_EVERY seconds, so a down LLM is seen
    recovering even when no unclear replies arrive. No call when off or killed."""
    global _last_llm_check
    if not llm.enabled() or kill_switch_on():
        return
    if time.monotonic() - _last_llm_check >= LLM_CHECK_EVERY:
        _last_llm_check = time.monotonic()
        llm_ok(session)


def reset_llm_check_timer() -> None:
    global _last_llm_check
    _last_llm_check = 0.0


def sender_status(session: Session) -> str:
    """down while the fail switch is on or a check-in send failed and was not retried yet."""
    if sender.fail_switch_on():
        return "down"
    return "down" if scheduler.open_send_failures(session) else "ok"


def set_send_fail(session: Session, on: bool) -> None:
    """Demo switch only. Check-ins that failed stay listed until they are retried (or the
    patient's next send succeeds): restoring the sender does not send them by itself."""
    sender.set_fail_switch(on)


RETRY_SKIP = {"opted_out", "no_consent", "nothing_due"}  # nothing left to send: close the event


def retry_failed_sends(session: Session) -> dict:
    """Send again every check-in whose send failed. Each try uses the usual 1 retry."""
    at = scheduler.now()
    results = []
    for ev in scheduler.open_send_failures(session):
        if ev.resolved:  # closed by an earlier send in this loop
            continue
        if ev.patient_id is None or session.get(Patient, ev.patient_id) is None:
            if not sender.fail_switch_on():  # older event with no patient: nothing to resend
                scheduler.resolve_send_failures(session, [ev], at, "old send failure cleared")
            results.append({"patient_id": None, "result": "cleared" if not sender.fail_switch_on() else "failed"})
            continue
        patient = session.get(Patient, ev.patient_id)
        try:
            scheduler.send_next_checkin(session, patient, at)
            results.append({"patient_id": patient.id, "result": "sent"})
        except scheduler.SendBlocked as e:
            if e.reason in RETRY_SKIP:
                scheduler.resolve_send_failures(session, [ev], at, f"patient #{patient.id}: {e.reason}, not resent")
            results.append({"patient_id": patient.id, "result": e.reason})
        session.refresh(ev)
    sent = sum(r["result"] == "sent" for r in results)
    return {"retried": len(results), "sent": sent, "still_failing": len(scheduler.open_send_failures(session)),
            "results": results, "sender": sender_status(session)}


def last_events(session: Session, n: int = 5) -> list[SystemEvent]:
    return session.exec(select(SystemEvent).order_by(SystemEvent.created_at.desc(), SystemEvent.id.desc())
                        .limit(n)).all()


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
