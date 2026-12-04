"""Phase 5: KPIs, health, send-fail simulation, dashboard page, eval card. No real Ollama."""

import json
import statistics
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import create_engine, inspect
from sqlmodel import func, select

from app import health, sender
from app.api import kpis
from app.db import engine, upgrade
from app.models import Checkin, Flag, Message, SystemEvent
from tests.conftest import NOON
from tests.test_llm import MODEL_TAGS, ollama, raises  # noqa: F401  (fixture)
from tests.test_pipeline import patient


# --- /api/kpis ----------------------------------------------------------------

def test_kpis_math_against_seed(seeded, client):
    k = client.get("/api/kpis").json()

    sent = seeded.exec(select(func.count()).select_from(Checkin).where(Checkin.sent_at.is_not(None))).one()
    replied = seeded.exec(select(func.count()).select_from(Checkin).where(Checkin.status == "replied")).one()
    assert (k["sent"], k["replied"]) == (sent, replied)
    assert k["reply_rate"] == round(replied / sent, 3)

    labels = seeded.exec(select(Message.label).where(Message.direction == "in")).all()
    assert None not in labels  # every seeded reply has a label
    assert k["replies"] == len(labels) and k["replies_ok"] == labels.count("ok")
    assert k["adherence"] == round(labels.count("ok") / len(labels), 3)

    # the 14 seeded flags: 8 open; 6 actioned after 25, 95, 180, 70, 40, 120 min (3 real, 3 false alarms)
    assert (k["open_flags"], k["actioned_flags"], k["real"], k["false_alarm"]) == (8, 6, 3, 3)
    assert k["median_minutes_to_action"] == round(statistics.median([25, 95, 180, 70, 40, 120]))

    weeks = k["checkins_by_week"]
    assert len(weeks) == 4 and weeks[-1]["week_start"] == "2026-11-30"  # NOON is Fri 4 Dec
    assert sum(w["sent"] for w in weeks) == sent  # all seeded history is within 4 weeks
    for w in weeks:
        assert w["sent"] == w["replied"] + w["missed"] + w["awaiting"]
    assert k["formulas"]["false_alarm_share"] == "false alarms / actioned flags with an outcome"


def test_kpi_false_alarm_share_matches_seeded_actioned_flags(seeded, client):
    actioned = seeded.exec(select(Flag).where(Flag.status == "actioned")).all()
    with_outcome = [f for f in actioned if f.outcome is not None]
    false_alarms = [f for f in with_outcome if f.outcome == "false_alarm"]
    k = client.get("/api/kpis").json()
    assert (k["false_alarm"], k["actioned_with_outcome"]) == (len(false_alarms), len(with_outcome)) == (3, 6)
    assert k["false_alarm_share"] == round(len(false_alarms) / len(with_outcome), 3) == 0.5


def test_dashboard_shows_the_negation_note(client):
    html = client.get("/dashboard").text
    assert "Rules flag negations like ‘ab nahi aata’ wrongly. See NOT_BUILT.md." in html


def test_flags_per_day_against_seed(seeded, client):
    k = client.get("/api/kpis").json()
    days = k["flags_by_day"]
    assert len(days) == 7 and days[-1]["date"] == NOON.date().isoformat()  # oldest first, today last
    flags = seeded.exec(select(Flag)).all()
    for d in days:
        assert d["flags"] == sum(f.created_at.date().isoformat() == d["date"] for f in flags)
    assert k["flags_today"] == days[-1]["flags"]
    assert k["flags_per_day"] == round(sum(d["flags"] for d in days) / 7, 1)
    assert k["flags_per_day"] > 0
    assert "flags_per_day" in k["formulas"]


def test_flags_per_day_counts_a_new_flag_today(seeded, client):
    before = client.get("/api/kpis").json()
    p = patient(seeded, "hinglish")
    client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "chakkar aa raha hai"})
    after = client.get("/api/kpis").json()  # a reply clears the cache
    assert after["flags_today"] == before["flags_today"] + 1


def test_dashboard_has_retry_button_and_flags_per_day_tile(client):
    html = client.get("/dashboard").text
    assert 'id="retry-sends"' in html and "Retry failed sends" in html
    js = client.get("/static/dashboard.js").text
    assert "/api/admin/retry-sends" in js and '"Flags per day"' in js


def test_doctor_screen_shows_system_alert(client):
    html = client.get("/doctor").text
    assert 'id="sys-alert"' in html and 'role="alert"' in html
    js = client.get("/static/doctor.js").text
    assert "/api/health" in js and "rules-only" in js


def test_seeded_ordinary_replies_are_ok_or_missed(seeded):
    flagged = set(seeded.exec(select(Flag.message_id).where(Flag.message_id.is_not(None))).all())
    rows = seeded.exec(select(Message).where(Message.direction == "in")).all()
    assert {m.label for m in rows if m.id not in flagged} <= {"ok", "missed"}


def test_kpis_cached_for_30_seconds_then_refreshed(seeded, client):
    first = client.get("/api/kpis").json()
    seeded.add(Flag(patient_id=1, category="red_flag", source="rules", reason="x", created_at=NOON))
    seeded.commit()
    assert client.get("/api/kpis").json()["open_flags"] == first["open_flags"]  # served from cache
    kpis._cache["at"] -= kpis.CACHE_SECONDS  # age the cache past 30 s
    assert client.get("/api/kpis").json()["open_flags"] == first["open_flags"] + 1


def test_doctor_action_refreshes_kpis_immediately(seeded, client, clock):
    before = client.get("/api/kpis").json()
    f = client.get("/api/flags?status=open").json()[0]
    clock(NOON + timedelta(minutes=5))
    client.post(f"/api/flags/{f['id']}/action", json={"action_type": "called", "outcome": "real"})
    after = client.get("/api/kpis").json()
    assert after["actioned_flags"] == before["actioned_flags"] + 1
    assert after["open_flags"] == before["open_flags"] - 1


def test_reply_labels_are_stored(seeded, client):
    p = patient(seeded, "en")
    for text in ["All good", "I am having a problem", "1", "chest pain", "STOP"]:
        client.post("/api/webhook/reply", json={"patient_id": p.id, "text": text})
    seeded.expire_all()
    got = [m.label for m in seeded.exec(select(Message).where(Message.patient_id == p.id,
                                                                Message.direction == "in")
                                        .order_by(Message.id)).all()][-5:]
    assert got == ["ok", "problem", "mild", "red_flag", "opted_out"]


def test_indexes_present(client):
    insp = inspect(engine)
    cols = lambda t: {tuple(ix["column_names"]) for ix in insp.get_indexes(t)}  # noqa: E731
    assert ("status",) in cols("flag") and ("created_at",) in cols("flag")
    assert ("patient_id",) in cols("message")
    assert ("status",) in cols("checkin")


def test_upgrade_adds_columns_and_indexes_to_old_db(tmp_path):
    old = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with old.begin() as c:
        c.exec_driver_sql("CREATE TABLE message (id INTEGER PRIMARY KEY, patient_id INTEGER, body VARCHAR)")
        c.exec_driver_sql("CREATE TABLE flag (id INTEGER PRIMARY KEY, status VARCHAR, created_at DATETIME)")
        c.exec_driver_sql("CREATE TABLE checkin (id INTEGER PRIMARY KEY, status VARCHAR)")
        c.exec_driver_sql("CREATE TABLE systemevent (id INTEGER PRIMARY KEY, kind VARCHAR, detail VARCHAR, "
                          "created_at DATETIME, resolved BOOLEAN)")
    upgrade(old)
    upgrade(old)  # safe to run twice
    insp = inspect(old)
    assert "label" in {c["name"] for c in insp.get_columns("message")}
    assert ("created_at",) in {tuple(ix["column_names"]) for ix in insp.get_indexes("flag")}
    assert "patient_id" in {c["name"] for c in insp.get_columns("systemevent")}


# --- /api/health -----------------------------------------------------------------

def test_health_not_enabled(seeded, client):
    h = client.get("/api/health").json()
    assert (h["llm"], h["sender"]) == ("not_enabled", "ok")
    assert h["llm_killed"] is False and h["send_fail_simulated"] is False


def test_health_llm_ok(seeded, client, ollama):  # noqa: F811
    assert client.get("/api/health").json()["llm"] == "ok"
    assert [r.url.path for r in ollama.requests] == ["/api/tags"]


def test_health_llm_down_then_recovers_on_recheck(seeded, client, ollama):  # noqa: F811
    ollama.tags = raises(httpx.ConnectError)
    assert client.get("/api/health").json()["llm"] == "down"
    assert client.get("/api/health").json()["llm"] == "down"
    assert len(ollama.requests) == 1  # re-checked at most every 10 s
    ollama.tags = lambda req: httpx.Response(200, json=MODEL_TAGS)
    health.reset_llm_check_timer()  # 10 s later
    h = client.get("/api/health").json()
    assert h["llm"] == "ok"
    assert [e["kind"] for e in h["last_events"]] == ["llm_recovered", "llm_down"]


def test_health_llm_killed_is_down_without_calling(seeded, client, ollama):  # noqa: F811
    client.post("/api/admin/llm-toggle")
    h = client.get("/api/health").json()
    assert (h["llm"], h["llm_killed"]) == ("down", True)
    assert ollama.requests == []


def test_health_sender_down(seeded, client):
    client.post("/api/admin/send-fail-toggle")
    h = client.get("/api/health").json()
    assert (h["sender"], h["send_fail_simulated"]) == ("down", True)


def test_health_last_events_newest_first_max_5(seeded, client):
    for i in range(7):
        seeded.add(SystemEvent(kind="send_failed", detail=f"e{i}", created_at=NOON + timedelta(minutes=i)))
    seeded.commit()
    events = client.get("/api/health").json()["last_events"]
    assert [e["detail"] for e in events] == ["e6", "e5", "e4", "e3", "e2"]


# --- send-fail simulation ---------------------------------------------------------

def count_deliveries(monkeypatch, fail_first=None):
    calls = []
    real = sender.deliver

    def deliver(phone, body):
        calls.append(phone)
        if fail_first is not None and len(calls) <= fail_first:
            raise sender.SendFailed("flaky")
        real(phone, body)

    monkeypatch.setattr(sender, "deliver", deliver)
    return calls


def test_send_fail_toggle_fails_sends_after_one_retry_and_recovers(seeded, client, monkeypatch):
    calls = count_deliveries(monkeypatch)
    p = patient(seeded, "en")
    out_before = len(seeded.exec(select(Message).where(Message.patient_id == p.id)).all())

    r = client.post("/api/admin/send-fail-toggle").json()
    assert r == {"send_fail_simulated": True, "sender": "down", "failed_sends": 0}
    r = client.post(f"/api/patients/{p.id}/checkin/send")
    assert r.status_code == 503 and r.json()["reason"] == "send_failed"
    assert "after 1 retry" in r.json()["message"]
    assert len(calls) == 2  # first try + one retry
    seeded.expire_all()
    [ev] = seeded.exec(select(SystemEvent).where(SystemEvent.kind == "send_failed")).all()
    assert "after 1 retry" in ev.detail and f"patient #{p.id}" in ev.detail and ev.resolved is False
    assert ev.patient_id == p.id
    assert len(seeded.exec(select(Message).where(Message.patient_id == p.id)).all()) == out_before

    # a second failed try for the same patient updates the one open event
    client.post(f"/api/patients/{p.id}/checkin/send")
    seeded.expire_all()
    assert len(seeded.exec(select(SystemEvent).where(SystemEvent.kind == "send_failed")).all()) == 1

    # restoring the sender does not send by itself: the failure stays until retried
    r = client.post("/api/admin/send-fail-toggle").json()
    assert r == {"send_fail_simulated": False, "sender": "down", "failed_sends": 1}
    h = client.get("/api/health").json()
    assert (h["sender"], h["failed_sends"]) == ("down", 1)

    r = client.post("/api/admin/retry-sends").json()
    assert (r["retried"], r["sent"], r["still_failing"], r["sender"]) == (1, 1, 0, "ok")
    seeded.expire_all()
    kinds = [e.kind for e in seeded.exec(select(SystemEvent).order_by(SystemEvent.id))]
    assert kinds == ["send_failed", "send_recovered"]
    assert all(e.resolved for e in seeded.exec(select(SystemEvent)))
    assert len(seeded.exec(select(Message).where(Message.patient_id == p.id)).all()) == out_before + 1
    assert client.get("/api/health").json()["failed_sends"] == 0


def test_retry_while_sender_still_down_keeps_the_failure(seeded, client):
    p = patient(seeded, "en")
    client.post("/api/admin/send-fail-toggle")
    client.post(f"/api/patients/{p.id}/checkin/send")
    r = client.post("/api/admin/retry-sends").json()
    assert (r["retried"], r["sent"], r["still_failing"], r["sender"]) == (1, 0, 1, "down")
    assert r["results"] == [{"patient_id": p.id, "result": "send_failed"}]
    seeded.expire_all()
    assert len(seeded.exec(select(SystemEvent).where(SystemEvent.kind == "send_failed")).all()) == 1


def test_retry_closes_failures_with_nothing_left_to_send(seeded, client):
    p = patient(seeded, "en")
    client.post("/api/admin/send-fail-toggle")
    client.post(f"/api/patients/{p.id}/checkin/send")
    client.post("/api/admin/send-fail-toggle")
    client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "STOP"})  # opted out meanwhile
    r = client.post("/api/admin/retry-sends").json()
    assert r["results"] == [{"patient_id": p.id, "result": "opted_out"}]
    assert (r["still_failing"], r["sender"]) == (0, "ok")


def test_next_successful_send_clears_that_patients_failure(seeded, client):
    p = patient(seeded, "en")
    client.post("/api/admin/send-fail-toggle")
    client.post(f"/api/patients/{p.id}/checkin/send")
    client.post("/api/admin/send-fail-toggle")
    assert client.post(f"/api/patients/{p.id}/checkin/send").status_code == 200
    h = client.get("/api/health").json()
    assert (h["sender"], h["failed_sends"]) == ("ok", 0)


def test_retry_with_nothing_failed(seeded, client):
    r = client.post("/api/admin/retry-sends").json()
    assert (r["retried"], r["sent"], r["still_failing"], r["sender"]) == (0, 0, 0, "ok")


def test_old_send_failure_without_patient_is_cleared_by_retry(seeded, client):
    seeded.add(SystemEvent(kind="send_failed", detail="old", created_at=NOON))
    seeded.commit()
    assert client.get("/api/health").json()["sender"] == "down"
    r = client.post("/api/admin/retry-sends").json()
    assert r["results"] == [{"patient_id": None, "result": "cleared"}] and r["sender"] == "ok"


def test_retry_rescues_a_single_failure(seeded, client, monkeypatch):
    calls = count_deliveries(monkeypatch, fail_first=1)
    p = patient(seeded, "en")
    assert client.post(f"/api/patients/{p.id}/checkin/send").status_code == 200
    assert len(calls) == 2
    seeded.expire_all()
    assert seeded.exec(select(SystemEvent).where(SystemEvent.kind == "send_failed")).first() is None


def test_replies_still_flag_while_sends_fail(seeded, client):
    """Safe failure: a red flag still reaches the doctor while the sender is down."""
    client.post("/api/admin/send-fail-toggle")
    p = patient(seeded, "hinglish")
    body = client.post("/api/webhook/reply", json={"patient_id": p.id, "text": "chakkar aa raha hai"}).json()
    assert body["flag_id"]


# --- pages and eval card ------------------------------------------------------------

def test_dashboard_page(client):
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "mock data" in r.text and "Demo controls" in r.text
    assert "cdn.jsdelivr.net/npm/chart.js" in r.text and "/static/dashboard.js" in r.text


@pytest.mark.parametrize("path", ["/chat", "/doctor", "/dashboard"])
def test_same_nav_on_all_three_pages(client, path):
    html = client.get(path).text
    for href in ('href="/chat"', 'href="/doctor"', 'href="/dashboard"'):
        assert href in html
    assert 'aria-current="page"' in html and "mock data" in html


def test_eval_card_missing_results(client, monkeypatch, tmp_path):
    monkeypatch.setattr(kpis, "RESULTS_PATH", tmp_path / "results.json")
    assert client.get("/api/eval/latest").json() == {"available": False, "message": "Run make eval"}


def test_eval_card_serves_the_committed_results(client):
    data = client.get("/api/eval/latest").json()
    on_disk = json.loads(kpis.RESULTS_PATH.read_text())
    assert data["available"] is True and "rows" not in data
    assert data["modes"] == on_disk["modes"]  # numbers passed through unchanged
    assert set(data["modes"]) == {"rules_only", "rules_plus_ollama"}
    assert "false_positive_rate" in data["formulas"]
