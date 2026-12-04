from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from app import scheduler
from app.api import kpis
from app.api.patients import get_patient, message_out
from app.bot.handler import handle_reply
from app.db import get_session

router = APIRouter(prefix="/api")


class ReplyIn(BaseModel):
    patient_id: int
    text: str


@router.post("/webhook/reply")
def webhook_reply(body: ReplyIn, session: Session = Depends(get_session)):
    """Simulates an inbound WhatsApp message (mock; no real WhatsApp API)."""
    if not body.text.strip():
        raise HTTPException(422, "text is empty")
    patient = get_patient(session, body.patient_id)
    result = handle_reply(session, patient, body.text, scheduler.now())
    kpis.clear_cache()
    return {
        "quick_reply": result["quick_reply"],
        "template": result["template"],
        "label": result["label"],
        "reason": result["reason"],
        "source": result["source"],
        "flag_id": result["flag"].id if result["flag"] else None,
        "inbound": message_out(result["inbound"]),
        "reply": message_out(result["reply"]),
    }
