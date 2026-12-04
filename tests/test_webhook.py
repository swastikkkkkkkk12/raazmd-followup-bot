from sqlmodel import select

from app.bot import messages
from app.models import Checkin, Message, Patient


def patient(session, language):
    return session.exec(select(Patient).where(
        Patient.language == language, Patient.consent == True, Patient.opted_out == False)).first()  # noqa: E712


def thread(session, pid):
    return session.exec(select(Message).where(Message.patient_id == pid).order_by(Message.id)).all()


def test_day7_going_well_is_logged(seeded, client):
    """Phase 1 check: send a check-in, tap "Going well", see it in the DB."""
    p = patient(seeded, "en")
    sent = client.post(f"/api/patients/{p.id}/checkin/send").json()
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "Going well"})
    assert r.status_code == 200, r.text
    assert r.json()["quick_reply"] == "going_well"

    seeded.expire_all()
    msgs = thread(seeded, p.id)
    assert msgs[-2].direction == "in" and msgs[-2].body == "Going well"
    assert msgs[-2].checkin_id == sent["checkin_id"]
    assert msgs[-1].direction == "out"
    assert msgs[-1].body == messages.render("ack_going_well", "en")
    ck = seeded.get(Checkin, sent["checkin_id"])
    assert ck.status == "replied" and ck.replied_at is not None


def test_hinglish_patient_gets_hinglish_ack(seeded, client):
    p = patient(seeded, "hinglish")
    client.post(f"/api/patients/{p.id}/checkin/send")
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "Sab theek chal raha hai"})
    assert r.json()["reply"]["body"] == messages.render("ack_going_well", "hinglish")


def test_english_button_from_hinglish_patient_still_maps(seeded, client):
    p = patient(seeded, "hinglish")
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "I missed a few days"})
    assert r.json()["template"] == "ack_missed"
    assert r.json()["reply"]["body"] == messages.render("ack_missed", "hinglish")


def test_unclear_free_text_gets_clarifying_question(seeded, client):
    p = patient(seeded, "en")
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "feeling a bit tired today"})
    assert r.json()["label"] == "unclear"
    assert r.json()["template"] == "clarify"
    assert r.json()["reply"]["body"] == messages.render("clarify", "en")
    seeded.expire_all()
    assert thread(seeded, p.id)[-2].body == "feeling a bit tired today"


def test_language_switch_changes_templates(seeded, client):
    p = patient(seeded, "en")
    assert client.post(f"/api/patients/{p.id}/language", json={"language": "hinglish"}).status_code == 200
    r = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "ok"})
    assert r.json()["reply"]["body"] == messages.render("ack_going_well", "hinglish")
    assert client.post(f"/api/patients/{p.id}/language", json={"language": "fr"}).status_code == 422


def test_webhook_rejects_empty_and_unknown(seeded, client):
    assert client.post("/api/webhook/reply", json={"patient_id": 1, "text": "  "}).status_code == 422
    assert client.post("/api/webhook/reply", json={"patient_id": 9999, "text": "hi"}).status_code == 404


def test_every_template_has_both_languages():
    for key, versions in messages.TEMPLATES.items():
        assert set(versions) == {"en", "hinglish"}, key
        assert all(v.strip() for v in versions.values()), key
    for key, labels in messages.QUICK_REPLIES.items():
        assert set(labels) == {"en", "hinglish"}, key
