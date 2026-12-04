"""Dashboard numbers (cached 30 s) and the latest eval results."""

import json
import statistics
import time
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlmodel import Session, func, select

from app import scheduler
from app.db import get_session
from app.models import Checkin, Flag, Message

router = APIRouter(prefix="/api")

CACHE_SECONDS = 30
_cache: dict = {}
RESULTS_PATH = Path(__file__).resolve().parents[2] / "eval" / "results.json"

FORMULAS = {
    "reply_rate": "replied check-ins / sent check-ins",
    "adherence": "replies labelled ok / all patient replies (STOP not counted)",
    "false_alarm_share": "false alarms / actioned flags with an outcome",
    "median_minutes_to_action": "median of (actioned_at - created_at) over actioned flags",
}


def clear_cache() -> None:
    _cache.clear()


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def compute(session: Session) -> dict:
    count = lambda stmt: session.exec(stmt).one()  # noqa: E731
    sent = count(select(func.count()).select_from(Checkin).where(Checkin.sent_at.is_not(None)))
    replied = count(select(func.count()).select_from(Checkin).where(Checkin.status == "replied"))

    labels = session.exec(select(Message.label).where(Message.direction == "in",
                                                      Message.label.is_not(None),
                                                      Message.label != "opted_out")).all()

    flags = session.exec(select(Flag)).all()
    actioned = [f for f in flags if f.status == "actioned"]
    with_outcome = [f for f in actioned if f.outcome in ("real", "false_alarm")]
    real = sum(f.outcome == "real" for f in with_outcome)
    false_alarm = sum(f.outcome == "false_alarm" for f in with_outcome)
    minutes = [(f.actioned_at - f.created_at).total_seconds() / 60 for f in actioned]

    now = scheduler.now()
    this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    weeks = []
    for i in range(3, -1, -1):
        start = this_monday - timedelta(weeks=i)
        rows = session.exec(select(Checkin.status).where(
            Checkin.sent_at >= start, Checkin.sent_at < start + timedelta(weeks=1))).all()
        weeks.append({"week_start": start.date().isoformat(), "sent": len(rows),
                      "replied": rows.count("replied"), "missed": rows.count("missed"),
                      "awaiting": rows.count("sent")})

    return {
        "reply_rate": _ratio(replied, sent), "replied": replied, "sent": sent,
        "adherence": _ratio(labels.count("ok"), len(labels)), "replies": len(labels),
        "replies_ok": labels.count("ok"),
        "open_flags": sum(f.status == "open" for f in flags),
        "actioned_flags": len(actioned),
        "real": real, "false_alarm": false_alarm, "actioned_with_outcome": len(with_outcome),
        "false_alarm_share": _ratio(false_alarm, len(with_outcome)),
        "median_minutes_to_action": round(statistics.median(minutes)) if minutes else None,
        "checkins_by_week": weeks,
        "formulas": FORMULAS,
        "computed_at": now.isoformat(),
        "cache_seconds": CACHE_SECONDS,
        "mock": True,
    }


@router.get("/kpis")
def kpis(session: Session = Depends(get_session)):
    if _cache and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    data = compute(session)
    _cache.update(at=time.monotonic(), data=data)
    return data


@router.get("/eval/latest")
def eval_latest():
    if not RESULTS_PATH.exists():
        return {"available": False, "message": "Run make eval"}
    data = json.loads(RESULTS_PATH.read_text())
    data.pop("rows", None)  # per-row detail stays in the file
    return {"available": True, **data}
