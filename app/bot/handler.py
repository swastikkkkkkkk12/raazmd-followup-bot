"""Inbound reply pipeline (PLAN.md, "Reply pipeline").

1. Save the message. "STOP" opts the patient out and gets the opt-out template.
2. Quick replies: "Going well" = ok, "I missed a few days" = missed,
   "I am having a problem" = follow-up question (1 mild, 2 worried, 3 talk to doctor).
   A reply of 2 or 3 to that question creates a flag.
3. Anything else goes through classify.py (rules first, LLM only when enabled and
   the rules say unclear). An LLM timeout or error writes SystemEvent(llm_down) and the
   rules result stands; a later successful call writes llm_recovered.
4. red_flag / stopped / asked_human create a Flag and get the "doctor has been told"
   template. unclear gets the clarifying template once per check-in.
5. While the LLM is enabled but down or killed, every flag gets source "rules_only".

Every reply the patient sees is a fixed template from messages.py.
"""

import re
from datetime import datetime

from sqlmodel import Session, select

from app import health, scheduler
from app.bot import classify, messages
from app.models import Checkin, Flag, Message, Patient, Prescription

QUICK_LABEL = {"going_well": "ok", "missed": "missed"}
ACK_FOR_LABEL = {"ok": "ack_going_well", "missed": "ack_missed"}
FOLLOWUP = {
    "1": (None, "mild"),
    "2": ("red_flag", "worried"),
    "3": ("asked_human", "wants to talk to doctor"),
}


def is_stop(text: str) -> bool:
    return re.sub(r"[^a-z]", "", text.lower()) == "stop"


def followup_choice(text: str) -> str | None:
    m = re.fullmatch(r"\s*([123])\s*[.)!]?\s*", text)
    return m.group(1) if m else None


def last_bot_template(session: Session, patient_id: int) -> str | None:
    last = session.exec(
        select(Message)
        .where(Message.patient_id == patient_id, Message.direction == "out")
        .order_by(Message.created_at.desc(), Message.id.desc())
    ).first()
    return messages.template_key(last.body) if last else None


def clarified_since_last_checkin(session: Session, patient_id: int) -> bool:
    last_sent = session.exec(
        select(Checkin.sent_at)
        .join(Prescription)
        .where(Prescription.patient_id == patient_id, Checkin.sent_at.is_not(None))
        .order_by(Checkin.sent_at.desc())
    ).first()
    stmt = select(Message.body).where(Message.patient_id == patient_id, Message.direction == "out")
    if last_sent:
        stmt = stmt.where(Message.created_at >= last_sent)
    return any(messages.template_key(b) == "clarify" for b in session.exec(stmt))


def handle_reply(session: Session, patient: Patient, text: str, at: datetime) -> dict:
    text = text.strip()
    prev_template = last_bot_template(session, patient.id)
    checkin = scheduler.open_checkin(session, patient.id)
    inbound = Message(patient_id=patient.id, checkin_id=checkin.id if checkin else None,
                      direction="in", body=text, created_at=at)
    session.add(inbound)
    if checkin:
        checkin.status = "replied"
        checkin.replied_at = at
        session.add(checkin)
    session.flush()  # inbound.id for the flag

    quick = messages.quick_reply_id(text)
    label = reason = source = None
    if is_stop(text):
        patient.opted_out = True
        session.add(patient)
        label, template = "opted_out", "opt_out"
    elif quick == "problem":
        label, template = "problem", "followup_problem"
    elif quick in QUICK_LABEL:
        label, source = QUICK_LABEL[quick], "rules"
        template = ACK_FOR_LABEL[label]
    elif prev_template == "followup_problem" and (choice := followup_choice(text)):
        label, what = FOLLOWUP[choice]
        reason, source = f"follow-up reply {choice}: {what}", "rules"
        template = "followup_mild" if label is None else "doctor_told"
        label = label or "mild"
    else:
        c = classify.classify(text)
        label, reason, source = c["label"], c["reason"], c["source"]
        if c["llm"] == "down":
            health.record_llm(session, False, c["llm_detail"])
        elif c["llm"] in ("ok", "invalid"):
            health.record_llm(session, True)  # Ollama answered, so it is up
        if label in classify.FLAG_LABELS:
            template = "doctor_told"
        elif label in ACK_FOR_LABEL:
            template = ACK_FOR_LABEL[label]
        elif clarified_since_last_checkin(session, patient.id):
            template = "ack_free_text"  # already asked once; don't nag
        else:
            template = "clarify"

    inbound.label = label
    flag = None
    if label in classify.FLAG_LABELS:
        if source == "rules" and health.llm_degraded(session):
            source = "rules_only"
        flag = Flag(patient_id=patient.id, message_id=inbound.id, category=label,
                    source=source, reason=reason or "", created_at=at)
        session.add(flag)

    outbound = Message(patient_id=patient.id, checkin_id=inbound.checkin_id, direction="out",
                       body=messages.render(template, patient.language), created_at=at)
    session.add(outbound)
    session.commit()
    for obj in (inbound, outbound) + ((flag,) if flag else ()):
        session.refresh(obj)
    return {"quick_reply": quick, "template": template, "label": label, "reason": reason,
            "source": source, "flag": flag, "inbound": inbound, "reply": outbound}
