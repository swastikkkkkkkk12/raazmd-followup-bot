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


def test_historical_flags(seeded):
    flags = seeded.exec(select(Flag)).all()
    assert len(flags) == 8
    assert {f.status for f in flags} == {"open", "actioned"}
    actioned = [f for f in flags if f.status == "actioned"]
    assert {f.outcome for f in actioned} == {"real", "false_alarm"}
    assert all(f.actioned_at > f.created_at for f in actioned)
    assert all(f.outcome is None and f.actioned_at is None for f in flags if f.status == "open")
    assert {"red_flag", "stopped", "asked_human", "no_reply"} <= {f.category for f in flags}
    assert {"rules", "rules_only", "llm"} <= {f.source for f in flags}


def test_seeded_rule_flags_match_what_the_rules_say(seeded):
    """Every rule flag's reason is the phrase the rules really match in that reply."""
    from app.bot import rules
    for f in seeded.exec(select(Flag).where(Flag.message_id.is_not(None))):
        body = seeded.get(Message, f.message_id).body
        r = rules.classify(body)
        if f.source == "llm":
            assert r["label"] == "unclear", body
        else:
            assert (r["label"], r["phrase"]) == (f.category, f.reason), body


def test_seeded_no_reply_flag_matches_checkins(seeded):
    [f] = seeded.exec(select(Flag).where(Flag.category == "no_reply")).all()
    rx = seeded.exec(select(Prescription).where(Prescription.patient_id == f.patient_id)).one()
    cks = {c.day_offset: c.status for c in seeded.exec(select(Checkin).where(Checkin.prescription_id == rx.id))}
    assert cks["2"] == cks["7"] == "missed"
    from app import scheduler
    assert scheduler.sweep(seeded, NOON) == []  # the scheduler would not add a second one


def test_no_checkins_sent_without_consent(seeded):
    for p in seeded.exec(select(Patient).where(Patient.consent == False)):  # noqa: E712
        assert seeded.exec(select(Message).where(Message.patient_id == p.id)).first() is None
