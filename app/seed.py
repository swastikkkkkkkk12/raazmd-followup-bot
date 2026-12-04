"""30 mock patients with 14 days of check-in history. No flags yet.

Everything here is fake: names, masked numbers, doctors. Plans are named
"Plan A/B/C" only; no medicine names.
"""

import random
from datetime import datetime, timedelta

from sqlmodel import Session, func, select

from app import scheduler
from app.bot import messages
from app.db import engine, reset_db
from app.models import Checkin, Message, Patient, Prescription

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

# Seeded replies: ordinary answers only (flags arrive with phase 4 seed data).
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
            ack = {"going_well": "ack_going_well", "missed": "ack_missed"}.get(quick, "ack_free_text")
            ck.status, ck.replied_at = "replied", replied
            session.add(Message(patient_id=patient.id, checkin_id=ck.id, direction="in",
                                body=text, created_at=replied))
            session.add(Message(patient_id=patient.id, checkin_id=ck.id, direction="out",
                                body=messages.render(ack, lang), created_at=replied + timedelta(seconds=2)))
    session.commit()


def main() -> None:
    reset_db()
    with Session(engine) as session:
        seed(session)
        n = session.exec(select(func.count()).select_from(Patient)).one()
        statuses = session.exec(select(Checkin.status, func.count()).group_by(Checkin.status)).all()
        print(f"Seeded {n} mock patients. Check-ins: {dict(statuses)}")


if __name__ == "__main__":
    main()
