"""LLM classifier: a local Ollama model, used only for replies the rules call unclear.

It returns a label and a short reason for the doctor. It never writes text the
patient sees: every patient message is a fixed template in messages.py.

LLM_PROVIDER = ollama | none (default none). No API SDK: plain HTTP via httpx.
"""

import json
import os

import httpx

ALLOWED_LABELS = ("red_flag", "stopped", "asked_human", "ok", "missed", "unclear")
DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:7b"
TIMEOUT = 10.0  # seconds, per classify call
WARM_TIMEOUT = 60.0  # the startup warm-up may have to load the model from disk
KEEP_ALIVE = "30m"

# Tests replace this with httpx.MockTransport; None means real network.
TRANSPORT: httpx.BaseTransport | None = None

SYSTEM_PROMPT = """You classify one reply from a patient to a follow-up check-in about his prescription.
The reply may be in English, Hinglish (Hindi written in Latin letters) or a mix of both.

Choose exactly one label:
- red_flag: a side effect, symptom or feeling unwell (dizziness, stomach upset, pain, rash, itching, headache, nausea, chest pain, breathing trouble, anything worrying)
- stopped: he has stopped taking the medicine
- asked_human: he wants to talk to a doctor or a person
- ok: things are going fine, no problems
- missed: he missed or forgot some doses but has not stopped
- unclear: none of the above, or you are not sure

A symptom that is denied ("no pain", "chakkar nahi aata") is not a red flag.
Do not give advice. Do not write a message to the patient.
Answer with JSON only, no other text: {"label": "<one label>", "reason": "<under 15 words, English>"}

Examples:
Reply: My face gets hot and red about an hour after the dose.
{"label": "red_flag", "reason": "flushing after each dose"}
Reply: Honestly no complaints, it's working.
{"label": "ok", "reason": "no complaints"}
Reply: Maine ab lena chhod diya hai.
{"label": "stopped", "reason": "says he has stopped taking it"}
Reply: Haan theek hai, chakkar bilkul nahi aata.
{"label": "ok", "reason": "fine, denies dizziness"}
Reply: Weekend pe 2 din skip ho gaya, baaki sab fine.
{"label": "missed", "reason": "skipped 2 days at the weekend"}
Reply: Kya main kisi se baat kar sakta hoon about the plan?
{"label": "asked_human", "reason": "wants to talk to someone"}"""


class LLMUnavailable(Exception):
    """Timeout, connection error, HTTP error or kill switch: the LLM gave no answer."""


def provider() -> str:
    return os.getenv("LLM_PROVIDER", "none").strip().lower()


def enabled() -> bool:
    return provider() == "ollama"


def base_url() -> str:
    return os.getenv("OLLAMA_URL", DEFAULT_URL).strip().rstrip("/")


def model() -> str:
    return os.getenv("OLLAMA_MODEL", DEFAULT_MODEL).strip()


def client(timeout: float) -> httpx.Client:
    return httpx.Client(base_url=base_url(), timeout=timeout, transport=TRANSPORT)


def chat_payload(text: str) -> dict:
    return {
        "model": model(),
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Reply: {text}"},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
        "keep_alive": KEEP_ALIVE,
    }


def parse(content) -> dict:
    """Validate the model output. Anything invalid becomes unclear (valid=False)."""
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return {"label": "unclear", "reason": "invalid llm output: not json", "valid": False}
    if not isinstance(data, dict) or data.get("label") not in ALLOWED_LABELS:
        label = data.get("label") if isinstance(data, dict) else None
        return {"label": "unclear", "reason": f"invalid llm output: label {label!r}"[:200], "valid": False}
    reason = data.get("reason")
    return {"label": data["label"], "reason": str(reason)[:200] if reason else "", "valid": True}


def classify(text: str, timeout: float = TIMEOUT) -> dict:
    """{"label", "reason", "valid"}. Raises LLMUnavailable if no answer came back."""
    from app import health  # kill switch lives there; local import avoids a cycle

    if health.kill_switch_on():
        raise LLMUnavailable("kill switch on")
    try:
        with client(timeout) as c:
            r = c.post("/api/chat", json=chat_payload(text))
            r.raise_for_status()
            body = r.json()
    except httpx.TimeoutException as e:
        raise LLMUnavailable(f"timeout after {timeout:g}s") from e
    except httpx.HTTPStatusError as e:
        raise LLMUnavailable(f"ollama http {e.response.status_code}") from e
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"ollama unreachable: {type(e).__name__}") from e
    except ValueError:  # response body is not JSON at all
        return parse(None)
    message = body.get("message") if isinstance(body, dict) else None
    return parse(message.get("content") if isinstance(message, dict) else None)
