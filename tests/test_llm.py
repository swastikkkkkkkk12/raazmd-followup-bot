"""Ollama provider, health, kill switch and fallback. All HTTP is mocked (httpx.MockTransport);
the autouse guard in conftest fails any test that would reach a real server."""

import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import health
from app.bot import classify, llm, messages, rules
from app.main import app
from app.models import SystemEvent
from tests.test_pipeline import flags, patient, reply

UNCLEAR_TEXT = "my face gets hot and red after the dose"  # the rules have no phrase for this
MODEL_TAGS = {"models": [{"name": "qwen2.5:7b", "model": "qwen2.5:7b"}]}


def answer(content):
    """An Ollama /api/chat response whose message content is `content`."""
    return lambda req: httpx.Response(200, json={
        "model": "qwen2.5:7b", "message": {"role": "assistant", "content": content}, "done": True})


def label_answer(label, reason="test reason"):
    return answer(json.dumps({"label": label, "reason": reason}))


def raises(exc_cls):
    def handler(req):
        raise exc_cls("simulated", request=req)
    return handler


class FakeOllama:
    def __init__(self):
        self.requests = []
        self.chat = label_answer("ok")
        self.tags = lambda req: httpx.Response(200, json=MODEL_TAGS)

    def __call__(self, request):
        self.requests.append(request)
        route = {"/api/chat": self.chat, "/api/tags": self.tags}.get(request.url.path)
        return route(request) if route else httpx.Response(404)

    def chats(self):
        return [r for r in self.requests if r.url.path == "/api/chat"]


@pytest.fixture
def ollama(monkeypatch):
    """LLM_PROVIDER=ollama with a fake server. List it AFTER `client` so app startup
    (which would start the warm-up thread) runs before the provider is switched on."""
    fake = FakeOllama()
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(fake))
    return fake


def events(session, kind=None):
    session.expire_all()
    stmt = select(SystemEvent).order_by(SystemEvent.id)
    if kind:
        stmt = stmt.where(SystemEvent.kind == kind)
    return session.exec(stmt).all()


# --- llm.py: request and validation -----------------------------------------

def test_request_shape(ollama):
    ollama.chat = label_answer("red_flag", "flushing")
    llm.classify("face gets red")
    [req] = ollama.chats()
    assert str(req.url) == "http://ollama.test:11434/api/chat"
    body = json.loads(req.content)
    assert body["model"] == "qwen2.5:7b"
    assert body["stream"] is False and body["format"] == "json"
    assert body["options"] == {"temperature": 0} and body["keep_alive"] == "30m"
    assert req.extensions["timeout"]["read"] == 10
    system, user = body["messages"]
    assert system["role"] == "system" and user == {"role": "user", "content": "Reply: face gets red"}
    for label in llm.ALLOWED_LABELS:
        assert label in system["content"]
    assert "English, Hinglish" in system["content"] and "JSON only" in system["content"]


def test_prompt_has_six_examples_with_valid_labels():
    examples = [line for line in llm.SYSTEM_PROMPT.splitlines() if line.startswith('{"label"')]
    assert len(examples) == 6
    assert all(json.loads(e)["label"] in llm.ALLOWED_LABELS for e in examples)
    assert "nahi" in llm.SYSTEM_PROMPT  # the negation example


def test_url_and_model_from_env(ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://gpu-box:9999/")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    llm.classify("hi")
    req = ollama.chats()[0]
    assert str(req.url) == "http://gpu-box:9999/api/chat"
    assert json.loads(req.content)["model"] == "llama3.1:8b"


def test_defaults_when_env_unset(monkeypatch):
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert llm.base_url() == "http://localhost:11434"
    assert llm.model() == "qwen2.5:7b"
    assert llm.enabled() is False


def test_valid_json(ollama):
    ollama.chat = label_answer("stopped", "says he quit")
    assert llm.classify("x") == {"label": "stopped", "reason": "says he quit", "valid": True}


@pytest.mark.parametrize("content", [
    "not json at all",
    "",
    '["red_flag"]',
    '{"reason": "no label"}',
    '{"label": "maybe", "reason": "unknown label"}',
    '{"label": "RED_FLAG", "reason": "wrong case"}',
    '{"label": null}',
])
def test_invalid_output_becomes_unclear(ollama, content):
    ollama.chat = answer(content)
    out = llm.classify("x")
    assert out["label"] == "unclear" and out["valid"] is False


def test_non_json_http_body_becomes_unclear(ollama):
    ollama.chat = lambda req: httpx.Response(200, text="<html>proxy error</html>")
    assert llm.classify("x")["label"] == "unclear"


@pytest.mark.parametrize("handler,detail", [
    (raises(httpx.ReadTimeout), "timeout after 10s"),
    (raises(httpx.ConnectError), "ollama unreachable"),
    (lambda req: httpx.Response(500, json={"error": "model crashed"}), "ollama http 500"),
])
def test_no_answer_raises(ollama, handler, detail):
    ollama.chat = handler
    with pytest.raises(llm.LLMUnavailable, match=detail):
        llm.classify("x")


def test_kill_switch_fails_without_calling(ollama):
    health.set_kill_switch(True)
    with pytest.raises(llm.LLMUnavailable, match="kill switch"):
        llm.classify("x")
    assert ollama.requests == []


def test_provider_none_never_calls_llm():
    assert rules.classify("hmm")["label"] == "unclear"
    assert classify.classify("hmm")["llm"] is None  # and the conftest guard saw no request


# --- the reply pipeline with the LLM on ------------------------------------

def test_rules_decide_first_llm_not_called(seeded, client, ollama):
    p = patient(seeded, "hinglish")
    body = reply(client, p, "chakkar aa raha hai")
    assert (body["label"], body["source"]) == ("red_flag", "rules")
    assert ollama.chats() == []


def test_llm_flags_what_rules_missed(seeded, client, ollama):
    assert rules.classify(UNCLEAR_TEXT)["label"] == "unclear"
    ollama.chat = label_answer("red_flag", "flushing after each dose")
    p = patient(seeded, "en")
    body = reply(client, p, UNCLEAR_TEXT)
    [flag] = flags(seeded, p.id)
    assert (flag.category, flag.source, flag.reason) == ("red_flag", "llm", "flushing after each dose")
    # the patient still only sees the fixed template, never LLM text
    assert body["reply"]["body"] == messages.render("doctor_told", "en")
    assert "flushing" not in body["reply"]["body"]


@pytest.mark.parametrize("label,template", [
    ("ok", "ack_going_well"), ("missed", "ack_missed"), ("unclear", "clarify")])
def test_llm_non_flag_labels(seeded, client, ollama, label, template):
    ollama.chat = label_answer(label)
    p = patient(seeded, "en")
    assert reply(client, p, UNCLEAR_TEXT)["template"] == template
    assert flags(seeded, p.id) == []


def test_timeout_falls_back_to_rules_and_logs_llm_down_once(seeded, client, ollama):
    ollama.chat = raises(httpx.ReadTimeout)
    p = patient(seeded, "en")
    body = reply(client, p, UNCLEAR_TEXT)
    assert (body["label"], body["source"], body["template"]) == ("unclear", "rules_only", "clarify")
    reply(client, p, "something else odd")
    [down] = events(seeded, "llm_down")
    assert "timeout" in down.detail and down.resolved is False
    assert flags(seeded, p.id) == []


def test_invalid_output_falls_back_without_llm_down(seeded, client, ollama):
    ollama.chat = answer('{"label": "very_bad"}')
    p = patient(seeded, "en")
    body = reply(client, p, UNCLEAR_TEXT)
    assert (body["label"], body["source"]) == ("unclear", "rules_only")
    assert events(seeded, "llm_down") == []


def test_while_ollama_is_down_rule_flags_are_rules_only(seeded, client, ollama):
    ollama.chat = raises(httpx.ConnectError)
    p = patient(seeded, "en")
    reply(client, p, UNCLEAR_TEXT)  # LLM fails -> llm_down
    body = reply(client, p, "chest pain since morning")
    [flag] = flags(seeded, p.id)
    assert (flag.category, flag.source, flag.reason) == ("red_flag", "rules_only", "chest pain")
    assert body["template"] == "doctor_told"


def test_recovery_writes_llm_recovered(seeded, client, ollama):
    ollama.chat = raises(httpx.ConnectError)
    p = patient(seeded, "en")
    reply(client, p, UNCLEAR_TEXT)
    ollama.chat = label_answer("ok")
    reply(client, p, UNCLEAR_TEXT)
    assert [e.kind for e in events(seeded)] == ["llm_down", "llm_recovered"]
    assert all(e.resolved for e in events(seeded))
    reply(client, p, "chest pain")
    assert flags(seeded, p.id)[-1].source == "rules"


def test_stored_down_state_does_not_stop_the_next_call(seeded, client, ollama):
    """'Down' left in the database (e.g. from before a restart) must not block the
    LLM: the next unclear reply still calls Ollama, and its answer recovers the state."""
    from tests.conftest import NOON
    seeded.add(SystemEvent(kind="llm_down", detail="ollama unreachable (earlier run)", created_at=NOON))
    seeded.commit()
    p = patient(seeded, "en")
    assert reply(client, p, "chest pain")["source"] == "rules_only"  # rules decide; no call needed
    assert ollama.chats() == []

    ollama.chat = label_answer("red_flag", "flushing after each dose")
    body = reply(client, p, UNCLEAR_TEXT)
    assert len(ollama.chats()) == 1  # attempted despite the stored "down"
    assert body["source"] == "llm"
    assert [e.kind for e in events(seeded)] == ["llm_down", "llm_recovered"]
    assert health.llm_status(seeded) == "ok"
    reply(client, p, "chakkar aa raha hai")
    assert flags(seeded, p.id)[-1].source == "rules"


def test_stored_down_still_retried_when_ollama_is_still_down(seeded, client, ollama):
    from tests.conftest import NOON
    seeded.add(SystemEvent(kind="llm_down", detail="earlier", created_at=NOON))
    seeded.commit()
    ollama.chat = raises(httpx.ConnectError)
    p = patient(seeded, "en")
    reply(client, p, UNCLEAR_TEXT)
    reply(client, p, UNCLEAR_TEXT)
    assert len(ollama.chats()) == 2  # every unclear reply tries again
    assert len(events(seeded, "llm_down")) == 1  # but the event is not duplicated


# --- health.py --------------------------------------------------------------

def test_llm_ok_when_model_present(session, ollama):
    assert health.llm_ok(session) is True
    assert [r.url.path for r in ollama.requests] == ["/api/tags"]
    assert events(session) == []


def test_llm_ok_accepts_latest_tag(session, ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "mymodel")
    ollama.tags = lambda req: httpx.Response(200, json={"models": [{"name": "mymodel:latest"}]})
    assert health.llm_ok(session) is True


def test_model_missing_is_down_once(session, ollama):
    ollama.tags = lambda req: httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}]})
    assert health.llm_ok(session) is False
    assert health.llm_ok(session) is False
    [down] = events(session, "llm_down")
    assert "qwen2.5:7b not found" in down.detail
    assert health.llm_status(session) == "down"


def test_ollama_down_then_recovered(session, ollama):
    ollama.tags = raises(httpx.ConnectError)
    assert health.llm_ok(session) is False
    ollama.tags = lambda req: httpx.Response(200, json=MODEL_TAGS)
    assert health.llm_ok(session) is True
    assert [e.kind for e in events(session)] == ["llm_down", "llm_recovered"]
    assert health.llm_status(session) == "ok"


def test_llm_ok_with_provider_none_does_nothing(session):
    assert health.llm_ok(session) is False
    assert health.llm_status(session) == "not_enabled"
    assert events(session) == []


# --- admin kill switch ------------------------------------------------------

def test_kill_switch_toggle(seeded, client, ollama):
    r = client.post("/api/admin/llm-toggle").json()
    assert r == {"llm_killed": True, "llm": "down"}
    assert events(seeded, "llm_down")[0].detail == "kill switch on"

    p = patient(seeded, "en")
    assert reply(client, p, UNCLEAR_TEXT)["source"] == "rules_only"
    reply(client, p, "chest pain")
    assert flags(seeded, p.id)[-1].source == "rules_only"
    assert ollama.chats() == []  # the switch fails calls before they leave the app

    r = client.post("/api/admin/llm-toggle").json()
    assert r == {"llm_killed": False, "llm": "ok"}  # re-checked /api/tags
    assert [e.kind for e in events(seeded)] == ["llm_down", "llm_recovered"]


def test_kill_switch_with_provider_none(seeded, client):
    r = client.post("/api/admin/llm-toggle").json()
    assert r == {"llm_killed": True, "llm": "not_enabled"}
    assert events(seeded) == []
    p = patient(seeded, "en")
    reply(client, p, "chest pain")
    assert flags(seeded, p.id)[-1].source == "rules"


# --- startup warm-up --------------------------------------------------------

def test_warm_up_runs_in_background_without_blocking_startup(session, ollama):
    release = threading.Event()

    def slow_tags(req):
        release.wait(5)
        return httpx.Response(200, json=MODEL_TAGS)

    ollama.tags = slow_tags
    with TestClient(app) as c:  # startup returns while Ollama is still "loading"
        thread = app.state.llm_warm_up
        assert thread is not None and thread.is_alive()
        assert c.get("/").status_code == 200
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    [warm] = ollama.chats()
    assert json.loads(warm.content)["messages"][1]["content"] == "Reply: hello"
    assert warm.extensions["timeout"]["read"] == llm.WARM_TIMEOUT


def test_warm_up_skips_dummy_call_when_ollama_down(session, ollama):
    ollama.tags = raises(httpx.ConnectError)
    health.warm_up()
    assert ollama.chats() == []
    assert len(events(session, "llm_down")) == 1


def test_no_warm_up_when_provider_none():
    assert health.start_warm_up() is None
