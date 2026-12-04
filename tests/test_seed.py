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
    assert len(flags) == 14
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


def test_seeded_no_reply_flags_match_checkins(seeded):
    no_reply = seeded.exec(select(Flag).where(Flag.category == "no_reply")).all()
    assert len(no_reply) == 2
    for f in no_reply:
        assert f.message_id is None and seeded.get(Patient, f.patient_id).language == "en"
        rx = seeded.exec(select(Prescription).where(Prescription.patient_id == f.patient_id)).one()
        cks = {c.day_offset: c.status for c in seeded.exec(select(Checkin).where(Checkin.prescription_id == rx.id))}
        assert cks["2"] == cks["7"] == "missed"
    assert {f.status for f in no_reply} == {"open"}
    from app import scheduler
    assert scheduler.sweep(seeded, NOON) == []  # the scheduler would not add duplicates


def _message_flags(session):
    out = []
    for f in session.exec(select(Flag).where(Flag.message_id.is_not(None))):
        out.append((f, session.get(Message, f.message_id), session.get(Patient, f.patient_id)))
    return out


def test_seed_scenarios_agree_with_the_real_rules():
    from app.bot import rules
    from app.seed import FLAG_SCENARIOS
    for text, _lang, label, phrase, source, *_ in FLAG_SCENARIOS:
        r = rules.classify(text)
        if source == "llm":
            assert r["label"] == "unclear", text
        else:  # rules and rules_only: the rules really catch it, with this phrase
            assert (r["label"], r["phrase"]) == (label, phrase), text


def test_english_and_hinglish_mix(seeded):
    from app.seed import FLAG_SCENARIOS
    lang_of = {text: lang for text, lang, *_ in FLAG_SCENARIOS}
    rows = _message_flags(seeded)
    assert len(rows) == 12
    for f, msg, p in rows:
        assert p.language == lang_of[msg.body]  # the patient's saved language matches the message
    english = [(f, m) for f, m, p in rows if p.language == "en"]
    assert len(english) == 6  # half of the 12 flagged messages
    assert sum(f.status == "open" for f, _ in english) >= 3
    assert sum(f.status == "actioned" for f, _ in english) >= 2
    assert sum(p.language == "hinglish" for _, _, p in rows) >= 3
    assert "side effect ho raha hai, feeling dizzy" in [m.body for _, m, _ in rows]
    assert {"I have been feeling dizzy since yesterday", "Stomach pain after taking it",
            "I stopped taking it, it is not working", "Can someone from the clinic call me?",
            "chest tightness since morning"} <= {m.body for _, m, _ in rows}


def test_actioned_flags_real_and_false_alarms(seeded):
    from app import scheduler
    now = scheduler.now()
    actioned = seeded.exec(select(Flag).where(Flag.status == "actioned")).all()
    by_body = {seeded.get(Message, f.message_id).body: f for f in actioned if f.message_id}
    assert sum(f.outcome == "real" for f in actioned) == 3
    assert sum(f.outcome == "false_alarm" for f in actioned) == 3
    for f in actioned:
        assert f.action_type in ("called", "messaged")
        assert f.created_at < f.actioned_at <= now
        assert now - f.actioned_at <= timedelta(days=7)
    assert len({(now - f.actioned_at).days for f in actioned}) >= 3  # spread over several days
    expected = {
        "I stopped feeling dizzy yesterday, much better now": ("red_flag", "rules", "false_alarm", "messaged", "en"),
        "pehle chakkar aata tha, ab nahi aata": ("red_flag", "rules", "false_alarm", "called", "hinglish"),
        "diet ke baare mein ek general question hai, kisi se pooch sakta hoon?":
            ("asked_human", "llm", "false_alarm", "messaged", "hinglish"),
        "chest tightness since morning": ("red_flag", "rules_only", "real", "called", "en"),
    }
    for body, (cat, source, outcome, action, lang) in expected.items():
        f = by_body[body]
        assert (f.category, f.source, f.outcome, f.action_type) == (cat, source, outcome, action), body
        assert seeded.get(Patient, f.patient_id).language == lang


def test_first_open_flag_is_an_english_red_flag(seeded, client):
    first = client.get("/api/flags?status=open").json()[0]
    assert first["category"] == "red_flag" and first["patient"]["language"] == "en"
    assert first["reply"] == "I have been feeling dizzy since yesterday"


def test_each_flag_has_two_earlier_messages_in_the_patients_language(seeded, client):
    from app import scheduler
    from app.bot import messages
    from app.seed import REPLIES
    for f in client.get("/api/flags").json():
        p = seeded.get(Patient, f["patient"]["id"])
        rx = scheduler.active_prescription(seeded, p.id)
        allowed_out = {messages.render(k, p.language) for k, v in messages.TEMPLATES.items()
                       if "{" not in v["en"]}
        allowed_out |= {scheduler.checkin_text(p, rx.plan_name, d) for d in ("2", "7", "14", "refill")}
        context = f["last_messages"] if f["reply"] is None else f["last_messages"][:-1]
        assert len(context) == 2, f
        for m in context:
            if m["direction"] == "out":
                assert m["body"] in allowed_out, (p.language, m["body"])
            else:
                assert m["body"] in REPLIES[p.language], (p.language, m["body"])


def test_no_checkins_sent_without_consent(seeded):
    for p in seeded.exec(select(Patient).where(Patient.consent == False)):  # noqa: E712
        assert seeded.exec(select(Message).where(Message.patient_id == p.id)).first() is None
