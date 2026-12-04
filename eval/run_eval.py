"""Measure the red-flag detector on eval/eval.csv and write eval/results.json.

Modes:
  rules_only         rules.classify() on every row
  rules_plus_ollama  the production path (classify.classify): rules first, the
                     local Ollama model only for rows the rules call unclear.
                     Real calls to OLLAMA_URL; skipped (reported as not
                     available) if Ollama or the model is missing, or with --no-llm.

A row is a "flag" when its label is red_flag, stopped or asked_human (the labels
that alert the doctor). Precision, recall and both false-alarm numbers are on that
flag / no-flag split; the confusion matrix uses all six labels.

Usage: python eval/run_eval.py [--no-llm]     (or: make eval)
"""

import csv
import json
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from app.bot import classify, llm, rules  # noqa: E402

CSV_PATH = ROOT / "eval" / "eval.csv"
RESULTS_PATH = ROOT / "eval" / "results.json"
LABELS = list(llm.ALLOWED_LABELS)  # red_flag, stopped, asked_human, ok, missed, unclear
FLAG_LABELS = set(classify.FLAG_LABELS)
GROUPS = ["all", "dev", "holdout", "en", "hinglish", "mixed"]

FORMULAS = {
    "flag": "label in {red_flag, stopped, asked_human}",
    "TP": "gold flag, predicted flag",
    "FP": "gold not flag, predicted flag",
    "FN": "gold flag, predicted not flag",
    "TN": "gold not flag, predicted not flag",
    "precision": "TP / (TP + FP)",
    "recall": "TP / (TP + FN)",
    "false_alarm_share": "FP / (TP + FP) = 1 - precision   (share of raised flags that were wrong)",
    "false_positive_rate": "FP / (FP + TN)   (share of non-flag replies that were flagged)",
    "label_accuracy": "rows with predicted label == gold label / rows",
    "confusion_matrix": "rows = gold label, columns = predicted label",
}


def load_rows(path: Path = CSV_PATH) -> list[dict]:
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        assert r["label"] in LABELS, r
        assert r["lang"] in ("en", "hinglish", "mixed"), r
        assert r["split"] in ("dev", "holdout"), r
    return rows


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def metrics(pairs: list[tuple[str, str]]) -> dict:
    """pairs = [(gold, predicted)]."""
    tp = sum(g in FLAG_LABELS and p in FLAG_LABELS for g, p in pairs)
    fp = sum(g not in FLAG_LABELS and p in FLAG_LABELS for g, p in pairs)
    fn = sum(g in FLAG_LABELS and p not in FLAG_LABELS for g, p in pairs)
    tn = sum(g not in FLAG_LABELS and p not in FLAG_LABELS for g, p in pairs)
    matrix = {g: {p: 0 for p in LABELS} for g in LABELS}
    for g, p in pairs:
        matrix[g][p] += 1
    return {
        "n": len(pairs), "TP": tp, "FP": fp, "FN": fn, "TN": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "false_alarm_share": _ratio(fp, tp + fp),
        "false_positive_rate": _ratio(fp, fp + tn),
        "label_accuracy": _ratio(sum(g == p for g, p in pairs), len(pairs)),
        "confusion_matrix": matrix,
    }


def in_group(row: dict, group: str) -> bool:
    return group == "all" or row["split"] == group or row["lang"] == group


def group_metrics(rows: list[dict], predicted: list[str]) -> dict:
    return {g: metrics([(r["label"], p) for r, p in zip(rows, predicted) if in_group(r, g)])
            for g in GROUPS}


def ollama_ready() -> tuple[bool, str]:
    try:
        r = httpx.get(f"{llm.base_url()}/api/tags", timeout=5)
        r.raise_for_status()
        names = {m.get("name") for m in r.json().get("models", [])}
    except (httpx.HTTPError, ValueError) as e:
        return False, f"ollama not reachable at {llm.base_url()} ({type(e).__name__})"
    if llm.model() not in names and f"{llm.model()}:latest" not in names:
        return False, f"model {llm.model()} not pulled (run: ollama pull {llm.model()})"
    return True, "ok"


def run_rules(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        res = rules.classify(r["text"])
        out.append({"predicted": res["label"], "reason": res["phrase"], "source": "rules"})
    return out


def run_rules_plus_ollama(rows: list[dict]) -> tuple[list[dict], dict]:
    os.environ["LLM_PROVIDER"] = "ollama"
    t0 = time.perf_counter()
    try:
        llm.classify("hello", timeout=llm.WARM_TIMEOUT)  # load the model; not timed below
    except llm.LLMUnavailable:
        pass
    warm_s = time.perf_counter() - t0

    out, latencies, errors, invalid = [], [], 0, 0
    for r in rows:
        if rules.classify(r["text"])["label"] != "unclear":
            res = classify.classify(r["text"])  # rules decide; no LLM call
            out.append({"predicted": res["label"], "reason": res["reason"], "source": res["source"]})
            continue
        t = time.perf_counter()
        res = classify.classify(r["text"])
        ms = round((time.perf_counter() - t) * 1000)
        latencies.append(ms)
        errors += res["llm"] == "down"
        invalid += res["llm"] == "invalid"
        out.append({"predicted": res["label"], "reason": res["reason"] or res["llm_detail"],
                    "source": res["source"], "llm_ms": ms})
    llm_stats = {
        "calls": len(latencies),
        "errors": errors,
        "invalid_outputs": invalid,
        "median_latency_ms": round(statistics.median(latencies)) if latencies else None,
        "max_latency_ms": max(latencies) if latencies else None,
        "warm_up_s": round(warm_s, 1),
        "note": "latency covers rows the rules called unclear (the only rows sent to the LLM); warm-up excluded",
    }
    return out, llm_stats


def fmt(v) -> str:
    return "n/a" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)


def print_mode(name: str, mode: dict) -> None:
    print(f"\n=== {name} ===")
    if mode.get("status") != "ok":
        print(f"  not run: {mode.get('reason')}")
        return
    cols = ["n", "TP", "FP", "FN", "TN", "precision", "recall", "false_alarm_share",
            "false_positive_rate", "label_accuracy"]
    print(f"  {'group':9}" + "".join(f"{c:>{max(len(c), 5) + 2}}" for c in cols))
    for g in GROUPS:
        m = mode["groups"][g]
        print(f"  {g:9}" + "".join(f"{fmt(m[c]):>{max(len(c), 5) + 2}}" for c in cols))
    if "llm" in mode:
        s = mode["llm"]
        print(f"  LLM: {s['calls']} calls, median {fmt(s['median_latency_ms'])} ms, "
              f"max {fmt(s['max_latency_ms'])} ms, errors {s['errors']}, invalid {s['invalid_outputs']}, "
              f"warm-up {s['warm_up_s']} s (not counted)")
    print("  confusion matrix, all rows (rows = gold, columns = predicted):")
    short = {"red_flag": "red_flag", "stopped": "stopped", "asked_human": "asked_hu",
             "ok": "ok", "missed": "missed", "unclear": "unclear"}
    print("  " + " " * 12 + "".join(f"{short[p]:>10}" for p in LABELS))
    for g in LABELS:
        row = mode["groups"]["all"]["confusion_matrix"][g]
        print(f"  {g:12}" + "".join(f"{row[p]:>10}" for p in LABELS))


def main(argv: list[str]) -> int:
    rows = load_rows()
    rule_preds = run_rules(rows)
    results = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "dataset": {"path": "eval/eval.csv", "rows": len(rows),
                    "dev": sum(r["split"] == "dev" for r in rows),
                    "holdout": sum(r["split"] == "holdout" for r in rows)},
        "formulas": FORMULAS,
        "modes": {"rules_only": {"status": "ok",
                                 "groups": group_metrics(rows, [p["predicted"] for p in rule_preds])}},
    }

    llm_preds = None
    ready, why = (False, "skipped with --no-llm") if "--no-llm" in argv else ollama_ready()
    if ready:
        llm_preds, llm_stats = run_rules_plus_ollama(rows)
        results["modes"]["rules_plus_ollama"] = {
            "status": "ok", "model": llm.model(), "llm": llm_stats,
            "groups": group_metrics(rows, [p["predicted"] for p in llm_preds])}
    else:
        results["modes"]["rules_plus_ollama"] = {"status": "not_available", "model": llm.model(), "reason": why}

    results["rows"] = [
        {**r, "rules_only": rp, **({"rules_plus_ollama": lp} if llm_preds else {})}
        for r, rp, lp in zip(rows, rule_preds, llm_preds or [None] * len(rows))
    ]
    RESULTS_PATH.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")

    print(f"Eval set: {len(rows)} rows ({results['dataset']['dev']} dev, {results['dataset']['holdout']} holdout)")
    for name, mode in results["modes"].items():
        print_mode(name, mode)
    print("\nFormulas:")
    for k, v in FORMULAS.items():
        print(f"  {k:20} {v}")
    print(f"\nWrote {RESULTS_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
