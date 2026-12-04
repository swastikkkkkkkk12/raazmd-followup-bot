"""Phase 6: docs exist and say what they must; one stylesheet, the palette, nav and empty states."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
read = lambda name: (ROOT / name).read_text()  # noqa: E731


def test_architecture_has_pipeline_diagram_table_and_production_plan():
    doc = read("ARCHITECTURE.md")
    assert "```mermaid" in doc and "flowchart" in doc
    for step in ("STOP", "Quick-reply", "rules.classify", "Ollama", "template", "Flag", "Doctor screen", "Dashboard"):
        assert step in doc, step
    assert "## What runs where" in doc and "| Part |" in doc
    assert "not RAG" in doc
    plan = doc.split("## Production plan", 1)[1]
    for item in ("WhatsApp Business API", "approved templates", "Consent store", "Audit log",
                 "Auth for the doctor screen", "Postgres", "Monitoring"):
        assert item in plan, item


def test_not_built_is_honest():
    doc = read("NOT_BUILT.md")
    for text in ("I stopped feeling dizzy", "pehle chakkar aata tha, ab nahi aata",
                 "kal se nahi khayi, mann nahi kiya", "10-row holdout is rough",
                 "No real WhatsApp", "No auth", "No medical advice"):
        assert text in doc, text


def test_not_built_llm_mistakes_match_the_eval_results():
    import json
    rows = json.loads(read("eval/results.json"))["rows"]
    flag = {"red_flag", "stopped", "asked_human"}
    llm_flag_errors = [r["text"] for r in rows if r["rules_plus_ollama"]["source"] == "llm"
                       and (r["label"] in flag) != (r["rules_plus_ollama"]["predicted"] in flag)]
    doc = read("NOT_BUILT.md")
    assert llm_flag_errors and all(t in doc for t in llm_flag_errors)


def test_demo_script_covers_every_step():
    doc = read("DEMO_SCRIPT.md")
    for text in ("I have been feeling dizzy since yesterday", "chakkar aa raha hai",
                 "side effect ho raha hai, feeling dizzy", "`STOP`", "**Called**", "**False alarm**",
                 "Kill LLM", "rules-only", "Fail sends", "Retry failed sends", "eval"):
        assert text in doc, text
    assert doc.count("*Say:*") >= 8  # a "what to say" line per step


def test_demo_script_messages_do_what_the_script_says():
    from app.bot import rules
    assert rules.classify("I have been feeling dizzy since yesterday")["label"] == "red_flag"
    assert rules.classify("chakkar aa raha hai")["label"] == "red_flag"
    assert rules.classify("side effect ho raha hai, feeling dizzy")["label"] == "red_flag"
    assert rules.classify("pehle chakkar aata tha, ab nahi aata")["label"] == "red_flag"  # the known false alarm
    assert rules.classify("chest pain since morning")["label"] == "red_flag"


def test_demo_script_patients_exist_and_flag_patients_start_clean(seeded):
    from sqlmodel import select
    from app.models import Flag, Patient
    from app.seed import DEMO_PATIENT_IDS
    named = re.findall(r"\*\*#(\d+) ([A-Za-z]+ [A-Z]\.) · (EN|Hinglish)\*\*", read("DEMO_SCRIPT.md"))
    assert len(named) == 7
    for pid, name, lang in named:
        p = seeded.get(Patient, int(pid))
        assert (p.name, p.language) == (name, "en" if lang == "EN" else "hinglish"), pid
        assert p.consent and not p.opted_out, pid
    assert DEMO_PATIENT_IDS <= {int(pid) for pid, _, _ in named}
    flagged = set(seeded.exec(select(Flag.patient_id)).all())
    assert not DEMO_PATIENT_IDS & flagged


def test_readme_quick_start_env_and_doc_links():
    doc = read("README.md")
    for cmd in ("make install", "make seed", "make run", "make test", "make eval"):
        assert cmd in doc, cmd
    for var in ("LLM_PROVIDER", "OLLAMA_URL", "OLLAMA_MODEL", "DATABASE_URL", "RAAZ_FAKE_TIME"):
        assert f"`{var}`" in doc, var
    for link in ("(ARCHITECTURE.md)", "(DEMO_SCRIPT.md)", "(NOT_BUILT.md)"):
        assert link in doc, link


def test_one_stylesheet_with_the_palette_and_inter():
    css = list((ROOT / "app/static").glob("*.css"))
    assert [c.name for c in css] == ["app.css"]
    text = css[0].read_text()
    assert "--teal: #0F5C5A" in text and "--amber: #9A4A06" in text
    assert re.search(r"font-family: Inter, system-ui", text)
    for html in (ROOT / "app/templates").glob("*.html"):
        assert "<style" not in html.read_text() and 'style="' not in html.read_text(), html.name


@pytest.mark.parametrize("path", ["/", "/chat", "/doctor", "/dashboard"])
def test_every_page_loads_inter_and_the_shared_stylesheet(client, path):
    html = client.get(path).text
    assert "family=Inter" in html and "/static/app.css" in html
    assert 'href="/chat"' in html and 'href="/doctor"' in html and 'href="/dashboard"' in html


def test_alerts_use_amber_not_red():
    css = read("app/static/app.css")
    alert = re.search(r"\.banner\.alert \{([^}]*)\}", css).group(1)
    assert "var(--amber" in alert
    assert "banner red" not in read("app/static/dashboard.js") + read("app/templates/doctor.html")


def test_empty_states_present(client):
    assert "No open flags" in client.get("/doctor").text and "No actioned flags yet" in client.get("/doctor").text
    assert 'id="weeks-empty"' in client.get("/dashboard").text
    assert "No patients yet" in client.get("/chat").text
    assert "No messages yet" in read("app/static/chat.js")
