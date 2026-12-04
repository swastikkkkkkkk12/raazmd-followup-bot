"""Rules first; the LLM only for replies the rules call unclear, and only when enabled.

With LLM_PROVIDER=none (the default) the LLM step is skipped entirely.
"""

import os

from app.bot import llm, rules

FLAG_LABELS = ("red_flag", "stopped", "asked_human")


def llm_enabled() -> bool:
    return os.getenv("LLM_PROVIDER", "none").strip().lower() not in ("", "none")


def classify(text: str) -> dict:
    """{"label", "reason", "source": rules|llm|rules_only, "llm_error": str|None}"""
    r = rules.classify(text)
    result = {"label": r["label"], "reason": r["phrase"], "source": "rules", "llm_error": None}
    if r["label"] != "unclear" or not llm_enabled():
        return result
    try:
        out = llm.classify(text)
    except Exception as e:  # timeout, network, bad key: keep the rules result
        return {**result, "source": "rules_only", "llm_error": f"{type(e).__name__}: {e}"}
    label = out.get("label") if isinstance(out, dict) else None
    if label not in llm.ALLOWED_LABELS:
        return result  # invalid output counts as unclear
    return {"label": label, "reason": str(out.get("reason") or "")[:200], "source": "llm", "llm_error": None}
