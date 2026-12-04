from datetime import datetime, time

import pytest
from sqlmodel import select

from app.models import Message, Patient
from app.scheduler import in_quiet_hours

Q_START, Q_END = time(22, 0), time(8, 0)


@pytest.mark.parametrize("t,quiet", [
    (time(22, 0), True), (time(23, 30), True), (time(0, 0), True), (time(7, 59), True),
    (time(8, 0), False), (time(12, 0), False), (time(21, 59), False),
])
def test_quiet_hours_window(t, quiet):
    assert in_quiet_hours(t, Q_START, Q_END) is quiet


def first_patient(session, **where):
    stmt = select(Patient)
    for k, v in where.items():
        stmt = stmt.where(getattr(Patient, k) == v)
    return session.exec(stmt).first()


def out_count(session, pid):
    return len(session.exec(select(Message).where(Message.patient_id == pid)).all())


def test_send_happy_path(seeded, client):
    p = first_patient(seeded, consent=True, opted_out=False)
    before = out_count(seeded, p.id)
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is True
    assert body["message"]["direction"] == "out"
    assert out_count(seeded, p.id) == before + 1


@pytest.mark.parametrize("field,value,reason", [
    ("consent", False, "no_consent"),
    ("opted_out", True, "opted_out"),
])
def test_send_blocked_by_consent_and_optout(seeded, client, field, value, reason):
    p = first_patient(seeded, **{field: value})
    before = out_count(seeded, p.id)
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 409
    assert r.json()["reason"] == reason
    assert out_count(seeded, p.id) == before


@pytest.mark.parametrize("hh,mm", [(22, 0), (23, 45), (3, 0), (7, 59)])
def test_send_blocked_in_quiet_hours(seeded, client, clock, hh, mm):
    clock(datetime(2026, 12, 4, hh, mm))
    p = first_patient(seeded, consent=True, opted_out=False)
    before = out_count(seeded, p.id)
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 409
    assert r.json()["reason"] == "quiet_hours"
    assert out_count(seeded, p.id) == before


def test_send_allowed_at_8am(seeded, client, clock):
    clock(datetime(2026, 12, 4, 8, 0))
    p = first_patient(seeded, consent=True, opted_out=False)
    assert client.post(f"/api/patients/{p.id}/checkin/send").status_code == 200


def test_send_uses_patient_language(seeded, client):
    p = first_patient(seeded, consent=True, opted_out=False, language="hinglish")
    body = client.post(f"/api/patients/{p.id}/checkin/send").json()["message"]["body"]
    assert body.startswith("Namaste")


def test_nothing_due_after_all_sent(seeded, client):
    p = first_patient(seeded, consent=True, opted_out=False)
    for _ in range(4):
        client.post(f"/api/patients/{p.id}/checkin/send")
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 409 and r.json()["reason"] == "nothing_due"
