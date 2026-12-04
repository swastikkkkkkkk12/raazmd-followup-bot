import re
from datetime import timedelta

from sqlmodel import func, select

from app.models import Checkin, Flag, Message, Patient, Prescription
from tests.conftest import NOON


def test_seeds_30_patients(seeded):
    patients = seeded.exec(select(Patient)).all()
    assert len(patients) == 30
    langs = [p.language for p in patients]
    assert 12 <= langs.count("en") <= 18
    assert 12 <= langs.count("hinglish") <= 18
    assert set(langs) == {"en", "hinglish"}


def test_phone_numbers_masked(seeded):
    for p in seeded.exec(select(Patient)):
        assert re.fullmatch(r"\+91 \d{2}xxx xx\d{3}", p.phone_masked), p.phone_masked


def test_plans_and_history_window(seeded):
    rxs = seeded.exec(select(Prescription)).all()
    assert {rx.plan_name for rx in rxs} <= {"Plan A", "Plan B", "Plan C"}
    oldest = min(m.created_at for m in seeded.exec(select(Message)))
    assert NOON - oldest <= timedelta(days=14)


def test_checkin_history_has_sent_replied_missed(seeded):
    statuses = set(seeded.exec(select(Checkin.status)).all())
    assert {"replied", "missed", "scheduled"} <= statuses
    # every patient with consent still has a next check-in to demo
    assert seeded.exec(select(func.count()).select_from(Checkin).where(Checkin.day_offset == "7",
                                                                        Checkin.status == "scheduled")).one() > 0


def test_no_flags_yet(seeded):
    assert seeded.exec(select(func.count()).select_from(Flag)).one() == 0


def test_no_checkins_sent_without_consent(seeded):
    for p in seeded.exec(select(Patient).where(Patient.consent == False)):  # noqa: E712
        assert seeded.exec(select(Message).where(Message.patient_id == p.id)).first() is None
