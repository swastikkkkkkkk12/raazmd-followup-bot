"""Which check-in goes next, and whether it may be sent right now."""

import os
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from app import sender
from app.bot import messages
from app.models import Checkin, Flag, Message, Patient, Prescription, SystemEvent

IST = ZoneInfo("Asia/Kolkata")
MISSED_AFTER = timedelta(hours=24)  # a sent check-in with no reply by then is missed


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
    body = checkin_text(patient, rx.plan_name, checkin.day_offset)
    try:
        sender.deliver_with_retry(patient.phone_masked, body)
    except sender.SendFailed as e:
        detail = (f"check-in not sent after {sender.RETRIES} retry: patient #{patient.id}, "
                  f"{_day_label(checkin.day_offset)} ({e})")
        ev = open_send_failures(session, patient.id)
        if ev:  # one open event per patient: a repeat failure updates it
            ev[0].detail, ev[0].created_at = detail, at
            session.add(ev[0])
        else:
            session.add(SystemEvent(kind="send_failed", created_at=at, detail=detail, patient_id=patient.id))
        session.commit()
        raise SendBlocked("send_failed")  # the check-in stays scheduled
    resolve_send_failures(session, open_send_failures(session, patient.id), at,
                          f"patient #{patient.id}: {_day_label(checkin.day_offset)} sent")
    msg = Message(patient_id=patient.id, checkin_id=checkin.id, direction="out", body=body, created_at=at)
    checkin.status = "sent"
    checkin.sent_at = at
    session.add(checkin)
    session.add(msg)
    session.commit()
    session.refresh(checkin)
    session.refresh(msg)
    return checkin, msg


def open_send_failures(session: Session, patient_id: int | None = None) -> list[SystemEvent]:
    q = select(SystemEvent).where(SystemEvent.kind == "send_failed", SystemEvent.resolved == False)  # noqa: E712
    if patient_id is not None:
        q = q.where(SystemEvent.patient_id == patient_id)
    return session.exec(q.order_by(SystemEvent.created_at)).all()


def resolve_send_failures(session: Session, events: list[SystemEvent], at: datetime, detail: str) -> None:
    """Mark send_failed events resolved; write send_recovered once none are left open."""
    if not events:
        return
    for ev in events:
        ev.resolved = True
        session.add(ev)
    session.flush()
    if not open_send_failures(session):
        session.add(SystemEvent(kind="send_recovered", detail=detail, created_at=at, resolved=True))
    session.commit()


def _day_label(day_offset: str) -> str:
    return "refill" if day_offset == "refill" else f"day {day_offset}"


def sweep(session: Session, at: datetime) -> list[Flag]:
    """The scheduler tick. Marks unanswered check-ins as missed after 24 h, then
    creates a no_reply flag when a prescription's two latest answered-or-missed
    check-ins are both missed. One flag per streak. Returns the new flags."""
    for ck in session.exec(select(Checkin).where(Checkin.status == "sent")):
        if ck.sent_at and at - ck.sent_at >= MISSED_AFTER:
            ck.status = "missed"
            session.add(ck)
    session.flush()

    new_flags = []
    for rx in session.exec(select(Prescription)):
        done = session.exec(
            select(Checkin)
            .where(Checkin.prescription_id == rx.id, Checkin.status.in_(("replied", "missed")))
            .order_by(Checkin.due_at)
        ).all()
        if len(done) < 2 or not all(ck.status == "missed" for ck in done[-2:]):
            continue
        streak_start = len(done)
        while streak_start > 0 and done[streak_start - 1].status == "missed":
            streak_start -= 1
        second = done[streak_start + 1]  # the check-in that made the streak two long
        already = session.exec(
            select(Flag).where(Flag.patient_id == rx.patient_id, Flag.category == "no_reply",
                               Flag.created_at >= second.sent_at)
        ).first()
        if already:
            continue
        a, b = done[streak_start], second
        flag = Flag(patient_id=rx.patient_id, category="no_reply", source="rules",
                    reason=f"no reply to 2 check-ins in a row ({_day_label(a.day_offset)}, {_day_label(b.day_offset)})",
                    created_at=at)
        session.add(flag)
        new_flags.append(flag)
    session.commit()
    return new_flags
