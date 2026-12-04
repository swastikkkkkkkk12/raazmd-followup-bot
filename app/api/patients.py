from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app import scheduler
from app.api import kpis
from app.bot import messages
from app.db import get_session
from app.models import Message, Patient

router = APIRouter(prefix="/api")

BLOCK_TEXT = {
    "no_consent": "Not sent: patient has not given consent.",
    "opted_out": "Not sent: patient opted out (STOP).",
    "quiet_hours": "Not sent: quiet hours (22:00 to 08:00 IST).",
    "nothing_due": "Nothing to send: all check-ins for this plan are done.",
    "send_failed": "Send failed after 1 retry (sender down). The check-in is still scheduled.",
}


def get_patient(session: Session, patient_id: int) -> Patient:
    patient = session.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(404, "patient not found")
    return patient


def message_out(m: Message) -> dict:
    return {"id": m.id, "direction": m.direction, "body": m.body,
            "checkin_id": m.checkin_id, "created_at": m.created_at.isoformat()}


def patient_out(session: Session, p: Patient) -> dict:
    rx = scheduler.active_prescription(session, p.id)
    nxt = scheduler.next_checkin(session, p.id)
    return {
        "id": p.id,
        "name": p.name,
        "phone_masked": p.phone_masked,
        "language": p.language,
        "consent": p.consent,
        "opted_out": p.opted_out,
        "quiet_hours": f"{p.quiet_start:%H:%M}-{p.quiet_end:%H:%M}",
        "plan_name": rx.plan_name if rx else None,
        "plan_day": (scheduler.now().date() - rx.approved_at.date()).days if rx else None,
        "next_checkin": {"day_offset": nxt.day_offset, "due_at": nxt.due_at.isoformat()} if nxt else None,
        "quick_replies": messages.quick_replies(p.language),
        "mock": True,
    }


@router.get("/patients")
def list_patients(session: Session = Depends(get_session)):
    return [patient_out(session, p) for p in session.exec(select(Patient).order_by(Patient.id))]


@router.get("/patients/{patient_id}")
def patient_detail(patient_id: int, session: Session = Depends(get_session)):
    return patient_out(session, get_patient(session, patient_id))


@router.get("/patients/{patient_id}/messages")
def patient_messages(patient_id: int, session: Session = Depends(get_session)):
    get_patient(session, patient_id)
    rows = session.exec(
        select(Message).where(Message.patient_id == patient_id).order_by(Message.created_at, Message.id)
    )
    return [message_out(m) for m in rows]


class LanguageIn(BaseModel):
    language: str


@router.post("/patients/{patient_id}/language")
def set_language(patient_id: int, body: LanguageIn, session: Session = Depends(get_session)):
    if body.language not in messages.LANGUAGES:
        raise HTTPException(422, f"language must be one of {messages.LANGUAGES}")
    patient = get_patient(session, patient_id)
    patient.language = body.language
    session.add(patient)
    session.commit()
    return patient_out(session, patient)


@router.post("/patients/{patient_id}/checkin/send")
def send_checkin(patient_id: int, session: Session = Depends(get_session)):
    patient = get_patient(session, patient_id)
    scheduler.sweep(session, scheduler.now())  # scheduler tick: missed check-ins, no_reply flags
    try:
        checkin, msg = scheduler.send_next_checkin(session, patient, scheduler.now())
    except scheduler.SendBlocked as e:
        return JSONResponse(status_code=503 if e.reason == "send_failed" else 409, content={
            "sent": False, "reason": e.reason, "message": BLOCK_TEXT[e.reason]})
    kpis.clear_cache()
    return {"sent": True, "checkin_id": checkin.id, "day_offset": checkin.day_offset,
            "message": message_out(msg)}
