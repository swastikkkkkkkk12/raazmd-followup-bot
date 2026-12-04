"""Eval set shape and metric maths. No LLM calls (rules-only path only)."""

import importlib.util
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("run_eval", ROOT / "eval" / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)


def test_eval_csv_shape():
    rows = run_eval.load_rows()
    assert len(rows) == 40
    assert Counter(r["split"] for r in rows) == {"dev": 30, "holdout": 10}
    langs = Counter(r["lang"] for r in rows)
    assert set(langs) == {"en", "hinglish", "mixed"} and min(langs.values()) >= 12
    assert len({r["text"] for r in rows}) == 40  # no duplicates


def test_metrics_formulas():
    pairs = [
        ("red_flag", "red_flag"),   # TP
        ("stopped", "red_flag"),    # TP (flag vs flag; label differs)
        ("ok", "red_flag"),         # FP
        ("red_flag", "unclear"),    # FN
        ("ok", "ok"), ("missed", "missed"), ("unclear", "ok"),  # TN x3
    ]
    m = run_eval.metrics(pairs)
    assert (m["TP"], m["FP"], m["FN"], m["TN"]) == (2, 1, 1, 3)
    assert m["precision"] == round(2 / 3, 3)
    assert m["recall"] == round(2 / 3, 3)
    assert m["false_alarm_share"] == round(1 / 3, 3)
    assert m["false_alarm_share"] == pytest.approx(1 - m["precision"], abs=0.001)
    assert m["false_positive_rate"] == 0.25
    assert m["label_accuracy"] == round(3 / 7, 3)
    assert m["confusion_matrix"]["stopped"]["red_flag"] == 1
    assert sum(sum(r.values()) for r in m["confusion_matrix"].values()) == 7


def test_metrics_undefined_when_no_flags():
    m = run_eval.metrics([("ok", "ok"), ("missed", "unclear")])
    assert m["precision"] is None and m["false_alarm_share"] is None
    assert m["recall"] is None and m["false_positive_rate"] == 0.0


def test_formulas_are_published():
    f = run_eval.FORMULAS
    assert f["false_alarm_share"].startswith("FP / (TP + FP) = 1 - precision")
    assert f["false_positive_rate"].startswith("FP / (FP + TN)")


def test_groups_cover_every_row():
    rows = run_eval.load_rows()
    g = run_eval.group_metrics(rows, [p["predicted"] for p in run_eval.run_rules(rows)])
    assert g["all"]["n"] == 40
    assert g["dev"]["n"] + g["holdout"]["n"] == 40
    assert g["en"]["n"] + g["hinglish"]["n"] + g["mixed"]["n"] == 40
