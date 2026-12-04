from fastapi import APIRouter, Depends
from sqlmodel import Session

from app import health, scheduler, sender
from app.api import kpis
from app.bot import llm
from app.db import get_session
from app.models import SystemEvent

router = APIRouter(prefix="/api")


def event_out(e: SystemEvent) -> dict:
    return {"id": e.id, "kind": e.kind, "detail": e.detail, "created_at": e.created_at.isoformat(),
            "resolved": e.resolved}


@router.get("/health")
def health_status(session: Session = Depends(get_session)):
    health.refresh_llm(session)
    return {
        "llm": health.llm_status(session),
        "sender": health.sender_status(session),
        "last_events": [event_out(e) for e in health.last_events(session)],
        "llm_killed": health.kill_switch_on(),
        "send_fail_simulated": sender.fail_switch_on(),
        "failed_sends": len(scheduler.open_send_failures(session)),  # check-ins waiting for a retry
    }


@router.post("/admin/llm-toggle")
def llm_toggle(session: Session = Depends(get_session)):
    """Demo kill switch: while on, every LLM call fails and the bot runs on rules only.
    Turning it off re-checks Ollama. With LLM_PROVIDER=none it changes nothing visible."""
    on = not health.kill_switch_on()
    health.set_kill_switch(on)
    if llm.enabled():
        if on:
            health.record_llm(session, False, "kill switch on")
        else:
            health.llm_ok(session)
    return {"llm_killed": on, "llm": health.llm_status(session)}


@router.post("/admin/send-fail-toggle")
def send_fail_toggle(session: Session = Depends(get_session)):
    """Demo: while on, check-in sends fail (1 retry, then a send_failed event).
    Turning it off does not resend: failed check-ins wait for POST /api/admin/retry-sends."""
    on = not sender.fail_switch_on()
    health.set_send_fail(session, on)
    return {"send_fail_simulated": on, "sender": health.sender_status(session),
            "failed_sends": len(scheduler.open_send_failures(session))}


@router.post("/admin/retry-sends")
def retry_sends(session: Session = Depends(get_session)):
    """The banner's Retry button: send every failed check-in again."""
    out = health.retry_failed_sends(session)
    kpis.clear_cache()
    return out
