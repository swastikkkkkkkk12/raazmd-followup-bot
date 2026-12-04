"""30 mock patients with 14 days of check-in history and 14 historical flags.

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


# Historical flags for the doctor screen: an English and Hinglish mix.
# (reply text, patient language, label, phrase the rules must match, source, outcome, action, minutes)
# outcome None = still open. "rules" and "rules_only" flags store the phrase rules.classify really
# returns for that text (checked below); the "llm" flag is a reply the rules call unclear.
FLAG_SCENARIOS = [
    # open. The first is the newest open red flag, so it is the first one the doctor sees.
    ("I have been feeling dizzy since yesterday", "en", "red_flag", "feeling dizzy", "rules", None, None, None),
    ("Stomach pain after taking it", "en", "red_flag", "stomach pain", "rules", None, None, None),
    ("sar dard bahut ho raha hai 2 din se", "hinglish", "red_flag", "sar dard", "rules", None, None, None),
    ("side effect ho raha hai, feeling dizzy", "hinglish", "red_flag", "side effect ho raha", "rules",
     None, None, None),
    ("Can someone from the clinic call me?", "en", "asked_human", "call me", "rules", None, None, None),
    ("doctor se baat karni hai, dose ke baare mein", "hinglish", "asked_human", "doctor se baat karni hai",
     "rules", None, None, None),
    # actioned, all within the last 7 days: 3 real, 3 false alarms.
    ("chest tightness since morning", "en", "red_flag", "chest tightness", "rules_only", "real", "called", 25),
    ("I stopped taking it, it is not working", "en", "stopped", "stopped taking", "rules", "real", "messaged", 95),
    ("dawai band kar di, budget ka issue hai", "hinglish", "stopped", "dawai band kar diya", "rules",
     "real", "messaged", 180),
    # real false alarms of the rules: "stopped feeling dizzy" and a negation too far from "chakkar"
    ("I stopped feeling dizzy yesterday, much better now", "en", "red_flag", "feeling dizzy", "rules",
     "false_alarm", "messaged", 70),
    ("pehle chakkar aata tha, ab nahi aata", "hinglish", "red_flag", "chakkar", "rules",
     "false_alarm", "called", 40),
    # a general question the LLM read as wanting a doctor
    ("diet ke baare mein ek general question hai, kisi se pooch sakta hoon?", "hinglish", "asked_human", None,
     "llm", "false_alarm", "messaged", 120),
]
LLM_SEED_REASON = "wants to ask someone a question (mock LLM reason)"
# no_reply flags: (patient language, outcome, action, minutes)
NO_REPLY_SCENARIOS = [("en", None, None, None), ("en", None, None, None)]
ACTIONED_WITHIN = timedelta(days=7)  # actioned flags are spread over the last 7 days
REPLY_DELAY = timedelta(minutes=35)  # when a flagged reply is added to an unanswered check-in
STANDALONE_DELAY = timedelta(hours=20)  # a message the patient sends later, on his own


def check_scenario(text: str, label: str, phrase: str | None, source: str) -> str:
    """The flag reason for a scenario, after checking it against the real rules."""
    res = rules.classify(text)
    if source == "llm":
        assert res["label"] == "unclear", (text, res)  # the LLM only sees what the rules miss
        return LLM_SEED_REASON
    assert (res["label"], res["phrase"]) == (label, phrase), (text, res)
    return phrase


# The patients DEMO_SCRIPT.md raises flags for live (Kunal C., Rajesh L., Rohan G., Varun J.,
# Deepak C.) get no historical flag, so each new flag in the demo is easy to spot. This set seeds
# cleanly at every time of day (checked every 15 min; the flags are placed relative to now).
DEMO_PATIENT_IDS = {13, 21, 2, 14, 16}


def _eligible(session: Session, language: str, used: set[int]) -> list[Patient]:
    return session.exec(select(Patient).where(
        Patient.language == language, Patient.consent == True, Patient.opted_out == False,  # noqa: E712
        Patient.id.not_in(used | DEMO_PATIENT_IDS)).order_by(Patient.id)).all()


def _checkins(session: Session, patient_id: int) -> dict[str, Checkin]:
    return {c.day_offset: c for c in session.exec(
        select(Checkin).join(Prescription).where(Prescription.patient_id == patient_id))}


def _make_no_reply(session: Session, now: datetime, language: str, used: set[int]) -> Flag:
    """Day 2 and day 7 both unanswered, day 14 not sent yet: the scheduler's two-missed rule."""
    for p in _eligible(session, language, used):
        cks = _checkins(session, p.id)
        d2, d7, d14 = cks["2"], cks["7"], cks["14"]
        if d14.status != "scheduled" or d7.sent_at is None or now - d7.sent_at < scheduler.MISSED_AFTER:
            continue
        for ck in (d2, d7):
            for m in session.exec(select(Message).where(Message.checkin_id == ck.id,
                                                        Message.created_at > ck.sent_at)):
                session.delete(m)  # the reply and the bot's ack to it
            ck.status, ck.replied_at = "missed", None
            session.add(ck)
        used.add(p.id)
        return Flag(patient_id=p.id, category="no_reply", source="rules",
                    reason="no reply to 2 check-ins in a row (day 2, day 7)",
                    created_at=d7.sent_at + scheduler.MISSED_AFTER)
    raise RuntimeError(f"seed: no {language} patient left for a no_reply flag")


def _earlier(session: Session, patient_id: int, at: datetime) -> int:
    return session.exec(select(func.count()).select_from(Message)
                        .where(Message.patient_id == patient_id, Message.created_at < at)).one()


def _reply_slots(session: Session, now: datetime, language: str, used: set[int]) -> list[tuple]:
    """Where a flagged reply can go so the doctor sees 2 earlier messages as context, newest first.
    (reply time, patient, check-in or None, existing reply or None). In order of preference:
    the reply to the patient's latest sent check-in (replacing it, or answering it if unanswered),
    else a later message the patient sends on his own (no check-in), as the handler stores it."""
    slots = []
    for p in _eligible(session, language, used):
        ck = session.exec(select(Checkin).join(Prescription)
                          .where(Prescription.patient_id == p.id, Checkin.sent_at.is_not(None))
                          .order_by(Checkin.sent_at.desc())).first()
        if ck is None:
            continue
        if ck.status == "replied":
            at = ck.replied_at
            inbound = session.exec(select(Message).where(Message.checkin_id == ck.id,
                                                         Message.direction == "in")).first()
        else:
            at, inbound = ck.sent_at + REPLY_DELAY, None
        if at <= now and _earlier(session, p.id, at) >= 2:
            slots.append((at, p, ck, inbound))
            continue
        last = session.exec(select(Message).where(Message.patient_id == p.id)
                            .order_by(Message.created_at.desc())).first()
        at = min(last.created_at + STANDALONE_DELAY, now - timedelta(minutes=10))
        if at > last.created_at and _earlier(session, p.id, at) >= 2:
            slots.append((at, p, None, None))
    return sorted(slots, key=lambda s: s[0], reverse=True)


def seed_flags(session: Session, now: datetime) -> None:
    """12 reply flags on seeded threads plus 2 no_reply flags (14 total)."""
    used: set[int] = set()
    flags = []
    for language, outcome, action, minutes in NO_REPLY_SCENARIOS:
        flag = _make_no_reply(session, now, language, used)
        if outcome:
            flag.status, flag.outcome, flag.action_type = "actioned", outcome, action
            flag.actioned_at = flag.created_at + timedelta(minutes=minutes)
        flags.append(flag)
    session.flush()

    first_open_at = None
    actioned_days: set[int] = set()
    for text, language, label, phrase, source, outcome, action, minutes in FLAG_SCENARIOS:
        reason = check_scenario(text, label, phrase, source)
        slots = _reply_slots(session, now, language, used)
        if outcome is None and label == "red_flag" and first_open_at is not None:
            slots = [sl for sl in slots if sl[0] < first_open_at]  # keep the first one newest
        if outcome:  # acted on within the last 7 days, preferring a day not used yet
            slots = [sl for sl in slots
                     if sl[0] >= now - ACTIONED_WITHIN and sl[0] + timedelta(minutes=minutes) < now]
            slots.sort(key=lambda sl: ((now - sl[0]).days in actioned_days, -sl[0].timestamp()))
        if not slots:
            raise RuntimeError(f"seed: no {language} patient left for {text!r}")
        at, patient, ck, inbound = slots[0]
        if outcome:
            actioned_days.add((now - at).days)
        if first_open_at is None:
            first_open_at = at
        if inbound is None:  # new message: an answer to an unanswered check-in, or standalone
            ck_id = ck.id if ck else None
            inbound = Message(patient_id=patient.id, checkin_id=ck_id, direction="in", body=text, created_at=at)
            ack = Message(patient_id=patient.id, checkin_id=ck_id, direction="out", body="",
                          created_at=at + timedelta(seconds=2))
            if ck:
                ck.status, ck.replied_at = "replied", at
                session.add(ck)
            session.add_all([inbound, ack])
            session.flush()
        else:
            ack = session.exec(select(Message).where(Message.checkin_id == ck.id, Message.direction == "out",
                                                     Message.created_at > at)).first()
        inbound.body, inbound.label = text, label
        ack.body = messages.render("doctor_told", patient.language)
        flag = Flag(patient_id=patient.id, message_id=inbound.id, category=label, source=source,
                    reason=reason, created_at=at)
        if outcome:
            flag.status, flag.outcome, flag.action_type = "actioned", outcome, action
            flag.actioned_at = flag.created_at + timedelta(minutes=minutes)
        session.add_all([inbound, ack])
        flags.append(flag)
        used.add(patient.id)
    session.add_all(flags)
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
