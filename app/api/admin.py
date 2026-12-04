from fastapi import APIRouter, Depends
from sqlmodel import Session

from app import health
from app.bot import llm
from app.db import get_session

router = APIRouter(prefix="/api/admin")


@router.post("/llm-toggle")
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
