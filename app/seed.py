"""30 mock patients with 14 days of check-in history and 8 historical flags.

Everything here is fake: names, masked numbers, doctors. Plans are named
"Plan A/B/C" only; no medicine names.
"""

import random
from datetime import datetime, timedelta

from sqlmodel import Session, func, select

from app import scheduler
from app.bot import messages, rules
from app.db import engine, reset_db
from app.models import Checkin, Flag, Message, Patient, Prescription

FIRST_NAMES = [
    "Aarav", "Rohan", "Vikram", "Arjun", "Karan", "Siddharth", "Rahul", "Aditya",
    "Nikhil", "Manish", "Pranav", "Harsh", "Kunal", "Varun", "Ankit", "Deepak",
    "Saurabh", "Gaurav", "Imran", "Farhan", "Rajesh", "Suresh", "Abhishek", "Mohit",
    "Yash", "Tarun", "Naveen", "Ritesh", "Amit", "Jatin",
]
PLANS = ["Plan A", "Plan B", "Plan C"]
DOCTORS = ["Dr. Demo One (mock)", "Dr. Demo Two (mock)", "Dr. Demo Three (mock)"]
NO_CONSENT = {5, 18}
OPTED_OUT = {11, 24}

# Ordinary seeded replies. Flagged replies are added by seed_flags() below.
REPLIES = {
    "en": ["Going well", "Going well", "I missed a few days", "All good, thanks",
           "Fine so far", "Doing okay, no complaints", "Busy week but on track"],
    "hinglish": ["Sab theek chal raha hai", "Sab theek chal raha hai", "Kuch din miss ho gaye",
                 "Sab badhiya hai", "Theek hai, roz le raha hoon", "Haan sab sahi hai"],
}


def fake_masked_phone(rng: random.Random) -> str:
    return f"+91 {rng.choice('6789')}{rng.randint(0, 9)}xxx xx{rng.randint(0, 999):03d}"


def checkin_offsets(days_supply: int) -> list[tuple[str, int]]:
    return [("2", 2), ("7", 7), ("14", 14), ("refill", days_supply - 3)]


def seed(session: Session, now: datetime | None = None, rng_seed: int = 7) -> None:
    rng = random.Random(rng_seed)
    now = now or scheduler.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    for i, first in enumerate(FIRST_NAMES):
        lang = "en" if i % 2 == 0 else "hinglish"
        patient = Patient(
            name=f"{first} {chr(65 + rng.randint(0, 25))}.",
            phone_masked=fake_masked_phone(rng),
            language=lang,
            consent=i not in NO_CONSENT,
            opted_out=i in OPTED_OUT,
        )
        session.add(patient)
        session.flush()

        # Day 2 done for everyone; ~40% next due day 7, ~45% day 14, ~15% refill.
        days_ago = rng.choice([3, 4, 5, 6] * 4 + list(range(7, 14)) * 2 + [14] * 2)
        rx = Prescription(
            patient_id=patient.id,
            plan_name=rng.choice(PLANS),
            approved_at=today - timedelta(days=days_ago) + timedelta(hours=rng.randint(10, 19)),
            days_supply=30,
            approved_by=rng.choice(DOCTORS),
        )
        session.add(rx)
        session.flush()

        approved_day = rx.approved_at.replace(hour=0, minute=0)
        for day_offset, days in checkin_offsets(rx.days_supply):
            due = approved_day + timedelta(days=days, hours=10)
            ck = Checkin(prescription_id=rx.id, day_offset=day_offset, due_at=due)
            session.add(ck)
            session.flush()
            if due > now or not patient.consent:
                continue  # stays scheduled

            ck.status, ck.sent_at = "sent", due
            session.add(Message(patient_id=patient.id, checkin_id=ck.id, direction="out",
                                body=scheduler.checkin_text(patient, rx.plan_name, day_offset),
                                created_at=due))
            if rng.random() < 0.3:
                # Not answered: missed after 24h, otherwise still waiting.
                ck.status = "missed" if now - due > timedelta(hours=24) else "sent"
                continue

            replied = due + timedelta(minutes=rng.randint(5, 360))
            if replied > now:
                continue  # reply not in yet
            text = rng.choice(REPLIES[lang])
            quick = messages.quick_reply_id(text)
            label = {"going_well": "ok", "missed": "missed"}.get(quick) or rules.classify(text)["label"]
            ack = {"ok": "ack_going_well", "missed": "ack_missed"}.get(label, "ack_free_text")
            ck.status, ck.replied_at = "replied", replied
            session.add(Message(patient_id=patient.id, checkin_id=ck.id, direction="in",
                                body=text, created_at=replied, label=label))
            session.add(Message(patient_id=patient.id, checkin_id=ck.id, direction="out",
                                body=messages.render(ack, lang), created_at=replied + timedelta(seconds=2)))
    session.commit()
    seed_flags(session, now)


# Historical flags: (reply text, expected label, source, outcome, action_type, minutes to action).
# outcome None = still open. Rule flags store the phrase the rules really match today;
# the one LLM flag is a reply the rules call unclear, with a mock LLM reason.
FLAG_SCENARIOS = [
    # open, newest first
    ("Since yesterday I feel dizzy when I stand up", "red_flag", "rules", None, None, None),
    ("sar dard bahut ho raha hai 2 din se", "red_flag", "rules", None, None, None),
    ("doctor se baat karni hai, dose ke baare mein", "asked_human", "rules", None, None, None),
    # actioned
    ("chest pain after taking it last night", "red_flag", "rules_only", "real", "called", 25),
    ("itching thodi si hai, shayad mosquito bite hai", "red_flag", "rules", "false_alarm", None, 130),
    ("dawai band kar di, budget ka issue hai", "stopped", "rules", "real", "messaged", 180),
    ("my face feels warm for a while after the dose", "red_flag", "llm", "false_alarm", None, 50),
]
LLM_SEED_REASON = "warm face after each dose (mock LLM reason)"


def _replied_checkins(session: Session) -> list[tuple[Patient, Checkin]]:
    """(patient, latest replied check-in) for consenting, opted-in patients, newest first."""
    out = []
    for p in session.exec(select(Patient).where(Patient.consent == True, Patient.opted_out == False)):  # noqa: E712
        ck = session.exec(
            select(Checkin).join(Prescription)
            .where(Prescription.patient_id == p.id, Checkin.status == "replied")
            .order_by(Checkin.replied_at.desc())
        ).first()
        if ck:
            out.append((p, ck))
    return sorted(out, key=lambda pc: pc[1].replied_at, reverse=True)


def seed_flags(session: Session, now: datetime) -> None:
    """7 reply flags on real seeded replies, plus 1 no_reply flag (8 total)."""
    used = set()
    candidates = _replied_checkins(session)
    for (text, label, source, outcome, action, minutes), (patient, ck) in zip(FLAG_SCENARIOS, candidates):
        res = rules.classify(text)
        if source == "llm":
            assert res["label"] == "unclear", (text, res)  # the LLM only sees what the rules miss
            reason = LLM_SEED_REASON
        else:
            assert res["label"] == label, (text, res)
            reason = res["phrase"]
        inbound, ack = session.exec(
            select(Message).where(Message.checkin_id == ck.id, Message.created_at >= ck.replied_at)
            .order_by(Message.created_at)
        ).all()[:2]
        inbound.body, inbound.label = text, label
        ack.body = messages.render("doctor_told", patient.language)
        flag = Flag(patient_id=patient.id, message_id=inbound.id, category=label, source=source,
                    reason=reason, created_at=inbound.created_at)
        if outcome:
            flag.status, flag.outcome, flag.action_type = "actioned", outcome, action
            flag.actioned_at = flag.created_at + timedelta(minutes=minutes)
        session.add_all([inbound, ack, flag])
        used.add(patient.id)

    # no_reply: a patient whose day 2 and day 7 check-ins both went unanswered.
    for p in session.exec(select(Patient).where(Patient.consent == True, Patient.opted_out == False)):  # noqa: E712
        if p.id in used:
            continue
        cks = {c.day_offset: c for c in session.exec(
            select(Checkin).join(Prescription).where(Prescription.patient_id == p.id))}
        d2, d7, d14 = cks["2"], cks["7"], cks["14"]
        if d14.status != "scheduled" or d7.sent_at is None or now - d7.sent_at < scheduler.MISSED_AFTER:
            continue
        for ck in (d2, d7):
            for m in session.exec(select(Message).where(Message.checkin_id == ck.id, Message.direction == "in")):
                session.delete(m)
            for m in session.exec(select(Message).where(Message.checkin_id == ck.id, Message.direction == "out",
                                                        Message.created_at > ck.sent_at)):
                session.delete(m)  # the ack to the deleted reply
            ck.status, ck.replied_at = "missed", None
            session.add(ck)
        session.add(Flag(patient_id=p.id, category="no_reply", source="rules",
                         reason="no reply to 2 check-ins in a row (day 2, day 7)",
                         created_at=d7.sent_at + scheduler.MISSED_AFTER))
        break
    session.commit()


def main() -> None:
    reset_db()
    with Session(engine) as session:
        seed(session)
        n = session.exec(select(func.count()).select_from(Patient)).one()
        statuses = session.exec(select(Checkin.status, func.count()).group_by(Checkin.status)).all()
        flags = session.exec(select(Flag.status, func.count()).group_by(Flag.status)).all()
        print(f"Seeded {n} mock patients. Check-ins: {dict(statuses)}. Flags: {dict(flags)}")


if __name__ == "__main__":
    main()
