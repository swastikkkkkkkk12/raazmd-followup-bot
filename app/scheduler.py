"""Which check-in goes next, and whether it may be sent right now."""

import os
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from app.bot import messages
from app.models import Checkin, Message, Patient, Prescription

IST = ZoneInfo("Asia/Kolkata")


def now() -> datetime:
    """Current IST time, naive. RAAZ_FAKE_TIME=HH:MM pins the clock for demos."""
    n = datetime.now(IST).replace(tzinfo=None, microsecond=0)
    fake = os.getenv("RAAZ_FAKE_TIME")
    if fake:
        h, m = (int(x) for x in fake.split(":"))
        n = n.replace(hour=h, minute=m, second=0)
    return n


def in_quiet_hours(t: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # window wraps midnight, e.g. 22:00-08:00


def send_block_reason(patient: Patient, at: datetime) -> str | None:
    if not patient.consent:
        return "no_consent"
    if patient.opted_out:
        return "opted_out"
    if in_quiet_hours(at.time(), patient.quiet_start, patient.quiet_end):
        return "quiet_hours"
    return None


def active_prescription(session: Session, patient_id: int) -> Prescription | None:
    return session.exec(
        select(Prescription)
        .where(Prescription.patient_id == patient_id)
        .order_by(Prescription.approved_at.desc())
    ).first()


def next_checkin(session: Session, patient_id: int) -> Checkin | None:
    rx = active_prescription(session, patient_id)
    if rx is None:
        return None
    return session.exec(
        select(Checkin)
        .where(Checkin.prescription_id == rx.id, Checkin.status == "scheduled")
        .order_by(Checkin.due_at)
    ).first()


def open_checkin(session: Session, patient_id: int) -> Checkin | None:
    """Latest sent check-in still waiting for a reply."""
    return session.exec(
        select(Checkin)
        .join(Prescription)
        .where(Prescription.patient_id == patient_id, Checkin.status == "sent")
        .order_by(Checkin.sent_at.desc())
    ).first()


def checkin_text(patient: Patient, plan_name: str, day_offset: str) -> str:
    return messages.render(
        f"checkin_{day_offset}", patient.language, name=patient.name.split()[0], plan=plan_name
    )


class SendBlocked(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def send_next_checkin(session: Session, patient: Patient, at: datetime) -> tuple[Checkin, Message]:
    """Send the next scheduled check-in now (demo: does not wait for its due date)."""
    reason = send_block_reason(patient, at)
    if reason:
        raise SendBlocked(reason)
    checkin = next_checkin(session, patient.id)
    if checkin is None:
        raise SendBlocked("nothing_due")
    rx = session.get(Prescription, checkin.prescription_id)
    msg = Message(
        patient_id=patient.id,
        checkin_id=checkin.id,
        direction="out",
        body=checkin_text(patient, rx.plan_name, checkin.day_offset),
        created_at=at,
    )
    checkin.status = "sent"
    checkin.sent_at = at
    session.add(checkin)
    session.add(msg)
    session.commit()
    session.refresh(checkin)
    session.refresh(msg)
    return checkin, msg
