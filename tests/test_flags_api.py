"""Doctor alert API: list, detail, action (Called / Messaged / False alarm)."""

from datetime import timedelta

import pytest
from sqlmodel import select

from app.models import Flag
from tests.conftest import NOON
from tests.test_pipeline import patient, reply


def test_doctor_page_serves(client):
    r = client.get("/doctor")
    assert r.status_code == 200
    assert "Doctor alerts" in r.text and "mock data" in r.text
    assert "/static/doctor.js" in r.text


def test_open_list_is_urgent_first(seeded, client):
    data = client.get("/api/flags?status=open").json()
    assert len(data) == 8 and all(f["status"] == "open" for f in data)
    cats = [f["category"] for f in data]
    order = {"red_flag": 0, "asked_human": 1, "stopped": 2, "no_reply": 3}
    assert cats == sorted(cats, key=order.get)
    assert all(f["mock"] is True for f in data)


def test_actioned_list(seeded, client):
    data = client.get("/api/flags?status=actioned").json()
    assert len(data) == 6
    assert all(f["minutes_to_action"] > 0 for f in data)
    assert client.get("/api/flags").json().__len__() == 14
    assert client.get("/api/flags?status=bogus").status_code == 422


def test_doctor_page_has_open_and_actioned_sections(client):
    html = client.get("/doctor").text
    assert 'id="flag-list"' in html and 'id="actioned-list"' in html
    assert html.index('id="flag-list"') < html.index('id="actioned-list"')  # actioned below open
    js = client.get("/static/doctor.js").text
    for words in ('"Called"', '"Messaged"', '"Real"', '"False alarm"'):
        assert words in js  # outcome chips carry words, not only colour


def test_detail_has_everything_for_a_10_second_read(seeded, client):
    f = client.get("/api/flags?status=open").json()[0]
    d = client.get(f"/api/flags/{f['id']}").json()
    assert d["patient"]["name"] and d["patient"]["phone_masked"]
    assert d["plan_name"].startswith("Plan ") and d["plan_day"] >= 0
    assert d["reply"] and d["why"].startswith("Rule matched")
    assert d["suggested_next_step"] in ("Call him today", "Check in by message")
    assert 1 <= len(d["last_messages"]) <= 3
    assert d["reply"] in [m["body"] for m in d["last_messages"]]
    assert client.get("/api/flags/9999").status_code == 404


def test_why_and_badges_by_source(seeded, client):
    by_source = {f["source"]: f for f in client.get("/api/flags").json()}
    assert by_source["rules_only"]["rules_only"] is True
    assert by_source["rules"]["rules_only"] is False
    assert by_source["llm"]["why"].startswith("LLM: ")
    no_reply = next(f for f in client.get("/api/flags").json() if f["category"] == "no_reply")
    assert no_reply["reply"] is None
    assert no_reply["why"].startswith("No reply to 2 check-ins")
    assert no_reply["suggested_next_step"] == "Check in by message"


@pytest.mark.parametrize("body", [
    {"action_type": "called", "outcome": "real"},
    {"action_type": "messaged", "outcome": "real"},
    {"action_type": "called", "outcome": "false_alarm"},
    {"action_type": "messaged", "outcome": "false_alarm"},
])
def test_action_sets_actioned_at_and_shows_in_db(seeded, client, clock, body):
    f = client.get("/api/flags?status=open").json()[0]
    clock(NOON + timedelta(minutes=7))
    r = client.post(f"/api/flags/{f['id']}/action", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "actioned" and out["actioned_at"]
    seeded.expire_all()
    row = seeded.get(Flag, f["id"])
    assert (row.status, row.action_type, row.outcome) == ("actioned", body["action_type"], body["outcome"])
    assert row.actioned_at == NOON + timedelta(minutes=7)
    assert out["minutes_to_action"] == round((row.actioned_at - row.created_at).total_seconds() / 60)
    assert f["id"] not in [x["id"] for x in client.get("/api/flags?status=open").json()]


@pytest.mark.parametrize("body", [
    {"action_type": None, "outcome": "false_alarm"},  # new false alarms must say called or messaged
    {"outcome": "false_alarm"},
    {"action_type": None, "outcome": "real"},
    {"action_type": "emailed", "outcome": "real"},
    {"action_type": "called", "outcome": "maybe"},
    {"outcome": "maybe"},
])
def test_invalid_action_rejected(seeded, client, body):
    f = client.get("/api/flags?status=open").json()[0]
    assert client.post(f"/api/flags/{f['id']}/action", json=body).status_code == 422
    seeded.expire_all()
    assert seeded.get(Flag, f["id"]).status == "open"


def test_second_action_is_refused_and_first_kept(seeded, client):
    f = client.get("/api/flags?status=open").json()[0]
    client.post(f"/api/flags/{f['id']}/action", json={"action_type": "called", "outcome": "real"})
    r = client.post(f"/api/flags/{f['id']}/action", json={"action_type": "messaged", "outcome": "false_alarm"})
    assert r.status_code == 409
    assert r.json()["flag"]["action_type"] == "called"


def test_old_false_alarm_without_action_stays_valid(seeded, client):
    """Rows saved before false alarms recorded an action still list and open normally."""
    f = seeded.exec(select(Flag).where(Flag.status == "open")).first()
    f.status, f.outcome, f.action_type, f.actioned_at = "actioned", "false_alarm", None, f.created_at + timedelta(minutes=9)
    seeded.add(f)
    seeded.commit()
    d = client.get(f"/api/flags/{f.id}").json()
    assert (d["status"], d["outcome"], d["action_type"], d["minutes_to_action"]) == ("actioned", "false_alarm", None, 9)
    assert f.id in [x["id"] for x in client.get("/api/flags?status=actioned").json()]
    assert client.get("/api/kpis").json()["actioned_with_outcome"] == 7


def test_doctor_false_alarm_asks_called_or_messaged(client):
    html = client.get("/doctor").text
    assert 'data-action="false_alarm"' in html and 'id="fa-choice"' in html
    assert 'data-fa="called"' in html and 'data-fa="messaged"' in html
    js = client.get("/static/doctor.js").text
    assert 'act(b.dataset.fa, "false_alarm")' in js and 'act(b.dataset.action, "real")' in js


def test_new_flag_from_chat_reaches_the_doctor(seeded, client):
    """Demo path: patient replies 3 to the follow-up, the doctor sees it and taps Called."""
    p = patient(seeded, "en")
    client.post(f"/api/patients/{p.id}/checkin/send")
    reply(client, p, "I am having a problem")
    flag_id = reply(client, p, "3")["flag_id"]
    open_ids = [f["id"] for f in client.get("/api/flags?status=open").json()]
    assert flag_id in open_ids
    d = client.get(f"/api/flags/{flag_id}").json()
    assert d["category"] == "asked_human" and d["why"] == "Follow-up: patient replied 3 (wants to talk to doctor)"
    assert [m["direction"] for m in d["last_messages"]] == ["out", "in", "out"]
    assert client.post(f"/api/flags/{flag_id}/action",
                       json={"action_type": "called", "outcome": "real"}).json()["status"] == "actioned"
    seeded.expire_all()
    assert seeded.exec(select(Flag).where(Flag.id == flag_id)).one().actioned_at is not None
