"""LLM classifier wrapper. Not enabled yet: LLM_PROVIDER=none, no API SDK installed.

When the LLM is decided, only this file changes. It must return strict JSON
{"label": ..., "reason": ...} with one of ALLOWED_LABELS and never produce
patient-facing text.
"""

ALLOWED_LABELS = ("red_flag", "stopped", "asked_human", "ok", "missed", "unclear")


def classify(text: str) -> dict:
    return {"label": "unclear", "reason": "llm not enabled"}
