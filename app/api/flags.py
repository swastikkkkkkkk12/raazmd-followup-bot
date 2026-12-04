"""Doctor alerts: list flags, read one, act on it (Called / Messaged / False alarm)."""

import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app import scheduler
from app.api import kpis
from app.api.patients import message_out
from app.db import get_session
from app.models import Flag, Message, Patient

router = APIRouter(prefix="/api")

CATEGORY_TEXT = {
    "red_flag": "Side effect / red flag",
    "stopped": "Stopped the medicine",
    "asked_human": "Asked to talk to a doctor",
    "no_reply": "No reply",
}
# Open flags are listed most urgent first, newest first within a category.
CATEGORY_ORDER = {"red_flag": 0, "asked_human": 1, "stopped": 2, "no_reply": 3}
NEXT_STEP = {
    "red_flag": "Call him today",
    "asked_human": "Call him today",
    "stopped": "Call him today",
    "no_reply": "Check in by message",
}
# A new action records how the doctor reached the patient and the verdict, real or false alarm.
# Older rows may have a false alarm with no action_type; they stay valid and show as "No contact".
ACTION_TYPES = ("called", "messaged")
OUTCOMES = ("real", "false_alarm")


def why_flagged(flag: Flag) -> str:
    if flag.category == "no_reply":
        return flag.reason[:1].upper() + flag.reason[1:]
    if flag.source == "llm":
        return f"LLM: {flag.reason}"
    if m := re.fullmatch(r"follow-up reply (\d): (.+)", flag.reason):
        return f"Follow-up: patient replied {m.group(1)} ({m.group(2)})"
    return f"Rule matched “{flag.reason}”"


def last_messages(session: Session, flag: Flag, n: int = 3) -> list[Message]:
    """The last n messages of the thread at the moment of the flag."""
    rows = session.exec(
        select(Message)
        .where(Message.patient_id == flag.patient_id, Message.created_at <= flag.created_at)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(n)
    ).all()
    return list(reversed(rows))


def minutes_to_action(flag: Flag) -> int | None:
    if not flag.actioned_at:
        return None
    return round((flag.actioned_at - flag.created_at).total_seconds() / 60)


def flag_out(session: Session, flag: Flag) -> dict:
    patient = session.get(Patient, flag.patient_id)
    rx = scheduler.active_prescription(session, flag.patient_id)
    reply = session.get(Message, flag.message_id) if flag.message_id else None
    return {
        "id": flag.id,
        "category": flag.category,
        "category_text": CATEGORY_TEXT.get(flag.category, flag.category),
        "source": flag.source,
        "rules_only": flag.source == "rules_only",
        "reason": flag.reason,
        "why": why_flagged(flag),
        "suggested_next_step": NEXT_STEP.get(flag.category, "Check in by message"),
        "reply": reply.body if reply else None,
        "status": flag.status,
        "action_type": flag.action_type,
        "outcome": flag.outcome,
        "created_at": flag.created_at.isoformat(),
        "actioned_at": flag.actioned_at.isoformat() if flag.actioned_at else None,
        "minutes_to_action": minutes_to_action(flag),
        "patient": {"id": patient.id, "name": patient.name, "phone_masked": patient.phone_masked,
                    "language": patient.language},
        "plan_name": rx.plan_name if rx else None,
        "plan_day": (flag.created_at.date() - rx.approved_at.date()).days if rx else None,
        "last_messages": [message_out(m) for m in last_messages(session, flag)],
        "mock": True,
    }


def get_flag(session: Session, flag_id: int) -> Flag:
    flag = session.get(Flag, flag_id)
    if flag is None:
        raise HTTPException(404, "flag not found")
    return flag


@router.get("/flags")
def list_flags(status: str | None = None, session: Session = Depends(get_session)):
    if status not in (None, "open", "actioned"):
        raise HTTPException(422, "status must be open or actioned")
    stmt = select(Flag)
    if status:
        stmt = stmt.where(Flag.status == status)
    flags = session.exec(stmt).all()
    if status == "open":
        flags.sort(key=lambda f: (CATEGORY_ORDER.get(f.category, 9), -f.created_at.timestamp()))
    else:
        flags.sort(key=lambda f: f.actioned_at or f.created_at, reverse=True)
    return [flag_out(session, f) for f in flags]


@router.get("/flags/{flag_id}")
def flag_detail(flag_id: int, session: Session = Depends(get_session)):
    return flag_out(session, get_flag(session, flag_id))


class ActionIn(BaseModel):
    action_type: str | None = None  # called | messaged (required for new actions)
    outcome: str  # real | false_alarm


@router.post("/flags/{flag_id}/action")
def act_on_flag(flag_id: int, body: ActionIn, session: Session = Depends(get_session)):
    flag = get_flag(session, flag_id)
    if body.action_type not in ACTION_TYPES or body.outcome not in OUTCOMES:
        raise HTTPException(422, "action_type must be called or messaged, outcome real or false_alarm")
    if flag.status == "actioned":
        return JSONResponse(status_code=409, content={"detail": "flag already actioned",
                                                      "flag": flag_out(session, flag)})
    flag.action_type, flag.outcome = body.action_type, body.outcome
    flag.status, flag.actioned_at = "actioned", scheduler.now()
    session.add(flag)
    session.commit()
    session.refresh(flag)
    kpis.clear_cache()
    return flag_out(session, flag)
