"""Rules first; the LLM only for replies the rules call unclear, and only when enabled.

With LLM_PROVIDER=none (the default) the LLM step is skipped entirely. The LLM
only picks a label; it never writes text the patient sees.
"""

from app.bot import llm, rules

FLAG_LABELS = ("red_flag", "stopped", "asked_human")


def classify(text: str) -> dict:
    """{"label", "reason", "source": rules|llm|rules_only,
        "llm": None (not called) | "ok" | "invalid" | "down", "llm_detail": str|None}"""
    r = rules.classify(text)
    result = {"label": r["label"], "reason": r["phrase"], "source": "rules", "llm": None, "llm_detail": None}
    if r["label"] != "unclear" or not llm.enabled():
        return result
    try:
        out = llm.classify(text)
    except llm.LLMUnavailable as e:  # timeout, error, kill switch: keep the rules result
        return {**result, "source": "rules_only", "llm": "down", "llm_detail": str(e)}
    if not out["valid"]:  # invalid output counts as unclear
        return {**result, "source": "rules_only", "llm": "invalid", "llm_detail": out["reason"]}
    return {"label": out["label"], "reason": out["reason"] or f"llm: {out['label']}",
            "source": "llm", "llm": "ok", "llm_detail": None}
