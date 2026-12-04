"""Reply pipeline: STOP, consent, quiet hours, flags, the 1/2/3 follow-up, two-missed rule."""

from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from app import scheduler
from app.bot import messages
from app.models import Checkin, Flag, Message, Patient, Prescription
from tests.conftest import NOON


def patient(session, language="en", **where):
    """First matching patient with no flags yet (the seed gives some patients flags)."""
    flagged = select(Flag.patient_id)
    stmt = select(Patient).where(Patient.language == language, Patient.id.not_in(flagged))
    for k, v in {"consent": True, "opted_out": False, **where}.items():
        stmt = stmt.where(getattr(Patient, k) == v)
    return session.exec(stmt).first()


def reply(client, p, text):
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": text})
    assert r.status_code == 200, r.text
    return r.json()


def flags(session, pid):
    session.expire_all()
    return session.exec(select(Flag).where(Flag.patient_id == pid).order_by(Flag.id)).all()


# --- STOP opt-out ---------------------------------------------------------

@pytest.mark.parametrize("text", ["STOP", "stop", " Stop. "])
def test_stop_opts_out_and_confirms(seeded, client, text):
    p = patient(seeded, "en")
    body = reply(client, p, text)
    assert body["template"] == "opt_out"
    assert body["reply"]["body"] == messages.render("opt_out", "en")
    seeded.expire_all()
    assert seeded.get(Patient, p.id).opted_out is True
    assert flags(seeded, p.id) == []


def test_stop_confirmation_in_hinglish(seeded, client):
    p = patient(seeded, "hinglish")
    assert reply(client, p, "STOP")["reply"]["body"] == messages.render("opt_out", "hinglish")


def test_no_checkins_after_stop(seeded, client):
    p = patient(seeded, "en")
    reply(client, p, "STOP")
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 409 and r.json()["reason"] == "opted_out"


def test_stopped_the_medicine_is_not_an_opt_out(seeded, client):
    p = patient(seeded, "en")
    body = reply(client, p, "I stopped the medicine")
    assert body["label"] == "stopped"
    seeded.expire_all()
    assert seeded.get(Patient, p.id).opted_out is False


# --- consent and quiet hours ---------------------------------------------

def test_no_consent_blocks_checkins(seeded, client):
    p = patient(seeded, "en", consent=False) or patient(seeded, "hinglish", consent=False)
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 409 and r.json()["reason"] == "no_consent"
    seeded.expire_all()
    assert seeded.exec(select(Message).where(Message.patient_id == p.id)).first() is None


def test_quiet_hours_block_checkins_but_not_replies(seeded, client, clock):
    """Quiet hours stop the bot starting a conversation; a patient who writes in at
    23:00 with a red flag still gets the fixed reply and the doctor is flagged."""
    p = patient(seeded, "en")
    clock(datetime(2026, 12, 4, 23, 0))
    assert client.post(f"/api/patients/{p.id}/checkin/send").json()["reason"] == "quiet_hours"
    body = reply(client, p, "chest pain since evening")
    assert body["template"] == "doctor_told"
    assert len(flags(seeded, p.id)) == 1


# --- flags from free text ---------------------------------------------------

@pytest.mark.parametrize("language,text,category,reason", [
    ("en", "feeling dizzy since yesterday", "red_flag", "feeling dizzy"),
    ("hinglish", "chakkar aa raha hai", "red_flag", "chakkar aa raha"),
    ("en", "I stopped the medicine last week", "stopped", "stopped the medicine"),
    ("hinglish", "dawai chhod di", "stopped", "dawai chhod di"),
    ("en", "please call me back", "asked_human", "call me back"),
    ("hinglish", "doctor se baat karni hai", "asked_human", "doctor se baat karni hai"),
])
def test_flag_created_with_matched_phrase(seeded, client, language, text, category, reason):
    p = patient(seeded, language)
    client.post(f"/api/patients/{p.id}/checkin/send")
    body = reply(client, p, text)
    assert body["template"] == "doctor_told"
    assert body["reply"]["body"] == messages.render("doctor_told", language)
    [flag] = flags(seeded, p.id)
    assert (flag.category, flag.reason, flag.source, flag.status) == (category, reason, "rules", "open")
    assert flag.message_id == body["inbound"]["id"]
    assert body["flag_id"] == flag.id


@pytest.mark.parametrize("text,template", [
    ("All good, thanks", "ack_going_well"),
    ("sab theek hai", "ack_going_well"),
    ("forgot to take it on Sunday", "ack_missed"),
    ("no pain at all, koi problem nahi", "ack_going_well"),
])
def test_ok_and_missed_create_no_flag(seeded, client, text, template):
    p = patient(seeded, "en")
    assert reply(client, p, text)["template"] == template
    assert flags(seeded, p.id) == []


def test_unclear_asks_to_clarify_only_once_per_checkin(seeded, client):
    p = patient(seeded, "en")
    client.post(f"/api/patients/{p.id}/checkin/send")
    assert reply(client, p, "hmm")["template"] == "clarify"
    assert reply(client, p, "not sure")["template"] == "ack_free_text"
    assert flags(seeded, p.id) == []


def test_clarify_resets_with_the_next_checkin(seeded, client, clock):
    p = patient(seeded, "en")
    client.post(f"/api/patients/{p.id}/checkin/send")
    assert reply(client, p, "hmm")["template"] == "clarify"
    clock(NOON + timedelta(minutes=5))
    assert client.post(f"/api/patients/{p.id}/checkin/send").status_code == 200
    clock(NOON + timedelta(minutes=6))
    assert reply(client, p, "hmm")["template"] == "clarify"


# --- quick replies and the 1/2/3 follow-up ---------------------------------

@pytest.mark.parametrize("language", ["en", "hinglish"])
def test_problem_button_sends_followup(seeded, client, language):
    p = patient(seeded, language)
    button = messages.QUICK_REPLIES["problem"][language]
    body = reply(client, p, button)
    assert body["template"] == "followup_problem"
    assert body["reply"]["body"] == messages.render("followup_problem", language)
    assert flags(seeded, p.id) == []


def test_followup_1_mild_creates_no_flag(seeded, client):
    p = patient(seeded, "en")
    reply(client, p, "I am having a problem")
    body = reply(client, p, "1")
    assert body["template"] == "followup_mild"
    assert flags(seeded, p.id) == []


@pytest.mark.parametrize("choice,category,reason", [
    ("2", "red_flag", "follow-up reply 2: worried"),
    ("3", "asked_human", "follow-up reply 3: wants to talk to doctor"),
    (" 3. ", "asked_human", "follow-up reply 3: wants to talk to doctor"),
])
def test_followup_2_or_3_creates_flag(seeded, client, choice, category, reason):
    p = patient(seeded, "hinglish")
    reply(client, p, "Mujhe problem ho rahi hai")
    body = reply(client, p, choice)
    assert body["template"] == "doctor_told"
    assert body["reply"]["body"] == messages.render("doctor_told", "hinglish")
    [flag] = flags(seeded, p.id)
    assert (flag.category, flag.reason, flag.source) == (category, reason, "rules")


def test_digit_without_followup_question_is_not_a_choice(seeded, client):
    p = patient(seeded, "en")
    body = reply(client, p, "3")
    assert body["label"] == "unclear"
    assert flags(seeded, p.id) == []


def test_free_text_after_followup_is_still_classified(seeded, client):
    p = patient(seeded, "en")
    reply(client, p, "I am having a problem")
    body = reply(client, p, "chakkar aa raha hai")
    assert body["label"] == "red_flag"
    assert flags(seeded, p.id)[0].reason == "chakkar aa raha"


def test_going_well_and_missed_buttons_map_to_labels(seeded, client):
    p = patient(seeded, "en")
    assert reply(client, p, "Going well")["label"] == "ok"
    assert reply(client, p, "Kuch din miss ho gaye")["label"] == "missed"
    assert flags(seeded, p.id) == []


# --- scheduler: two consecutive missed check-ins ---------------------------

T0 = datetime(2026, 11, 20, 10, 0)


def make_patient(session, statuses):
    """A patient whose check-ins (day 2, 7, 14, refill) have the given statuses."""
    p = Patient(name="Test P.", phone_masked="+91 98xxx xx000")
    session.add(p)
    session.flush()
    rx = Prescription(patient_id=p.id, plan_name="Plan A", approved_at=T0, approved_by="Dr. Demo (mock)")
    session.add(rx)
    session.flush()
    for (offset, days), status in zip([("2", 2), ("7", 7), ("14", 14), ("refill", 27)], statuses):
        due = T0 + timedelta(days=days)
        ck = Checkin(prescription_id=rx.id, day_offset=offset, due_at=due, status=status)
        if status != "scheduled":
            ck.sent_at = due
        if status == "replied":
            ck.replied_at = due + timedelta(hours=1)
        session.add(ck)
    session.commit()
    return p


def no_reply_flags(session, pid):
    return [f for f in flags(session, pid) if f.category == "no_reply"]


def test_two_missed_in_a_row_creates_no_reply_flag(session):
    p = make_patient(session, ["missed", "missed", "scheduled", "scheduled"])
    new = scheduler.sweep(session, T0 + timedelta(days=9))
    [flag] = no_reply_flags(session, p.id)
    assert flag in new or flag.id in [f.id for f in new]
    assert (flag.source, flag.status) == ("rules", "open")
    assert flag.reason == "no reply to 2 check-ins in a row (day 2, day 7)"


def test_sent_checkin_becomes_missed_after_24h_and_completes_the_pair(session):
    p = make_patient(session, ["missed", "sent", "scheduled", "scheduled"])
    day7 = T0 + timedelta(days=7)
    scheduler.sweep(session, day7 + timedelta(hours=23))
    assert no_reply_flags(session, p.id) == []  # day 7 still has time to reply
    scheduler.sweep(session, day7 + timedelta(hours=24))
    assert len(no_reply_flags(session, p.id)) == 1


def test_one_missed_is_not_enough(session):
    p = make_patient(session, ["replied", "missed", "scheduled", "scheduled"])
    scheduler.sweep(session, T0 + timedelta(days=9))
    assert no_reply_flags(session, p.id) == []


def test_missed_not_consecutive_is_not_flagged(session):
    p = make_patient(session, ["missed", "replied", "missed", "scheduled"])
    scheduler.sweep(session, T0 + timedelta(days=16))
    assert no_reply_flags(session, p.id) == []


def test_streak_is_flagged_once(session):
    p = make_patient(session, ["missed", "missed", "scheduled", "scheduled"])
    scheduler.sweep(session, T0 + timedelta(days=9))
    scheduler.sweep(session, T0 + timedelta(days=10))
    # third miss in the same streak: still one flag
    ck14 = session.exec(select(Checkin).where(Checkin.day_offset == "14")).first()
    ck14.status, ck14.sent_at = "missed", T0 + timedelta(days=14)
    session.add(ck14)
    session.commit()
    scheduler.sweep(session, T0 + timedelta(days=16))
    assert len(no_reply_flags(session, p.id)) == 1


def test_send_endpoint_runs_the_sweep(seeded, client, clock):
    """Two seeded misses get flagged when the scheduler ticks on a send."""
    p = make_patient(seeded, ["missed", "missed", "scheduled", "scheduled"])
    client.post(f"/api/patients/{p.id}/checkin/send")
    assert len(no_reply_flags(seeded, p.id)) == 1
