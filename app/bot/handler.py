"""Inbound reply pipeline. Phase 1: store and acknowledge, no classification."""

from datetime import datetime

from sqlmodel import Session

from app import scheduler
from app.bot import messages
from app.models import Message, Patient

ACK_FOR_QUICK_REPLY = {
    "going_well": "ack_going_well",
    "missed": "ack_missed",
    "problem": "ack_problem",
}


def handle_reply(session: Session, patient: Patient, text: str, at: datetime) -> dict:
    text = text.strip()
    checkin = scheduler.open_checkin(session, patient.id)
    inbound = Message(
        patient_id=patient.id,
        checkin_id=checkin.id if checkin else None,
        direction="in",
        body=text,
        created_at=at,
    )
    session.add(inbound)
    if checkin:
        checkin.status = "replied"
        checkin.replied_at = at
        session.add(checkin)

    # TODO(phase2): STOP opt-out goes here, before anything else.
    quick = messages.quick_reply_id(text)
    # TODO(phase2): quick replies map to labels ("problem" asks the 1/2/3 follow-up);
    # free text goes through classify.py (rules first, LLM when enabled) and may create a Flag.
    template = ACK_FOR_QUICK_REPLY.get(quick, "ack_free_text")

    outbound = Message(
        patient_id=patient.id,
        checkin_id=inbound.checkin_id,
        direction="out",
        body=messages.render(template, patient.language),
        created_at=at,
    )
    session.add(outbound)
    session.commit()
    session.refresh(inbound)
    session.refresh(outbound)
    return {"quick_reply": quick, "template": template, "inbound": inbound, "reply": outbound}
