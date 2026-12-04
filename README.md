# RaazMD follow-up bot (localhost demo, mock data)

A WhatsApp-style bot that checks in with patients on day 2, 7, 14 and at refill after a doctor approves a prescription. Every patient, number and message is **mock data**. There is no real WhatsApp API.

## How to run

```sh
make install   # creates .venv and installs requirements (Python 3.11+)
make seed      # resets raaz.db: 30 mock patients, 14 days of history
make run       # http://localhost:8000  (chat: /chat, doctor alerts: /doctor, dashboard: /dashboard)
make test      # pytest
make check     # pytest on a throwaway DB, ends with one PASS/FAIL line
make eval      # eval/eval.csv -> table + eval/results.json (uses local Ollama if running)
```

Check-ins are blocked during quiet hours (22:00 to 08:00 IST), as designed. To demo at night, pin the clock: `RAAZ_FAKE_TIME=14:00 make run`.

## Status

Built so far: Phase 0 (skeleton), Phase 1 (core loop and seed data) and Phase 2 (rules, reply pipeline, flags, opt-out), plus the optional Ollama LLM classifier, Phase 3 (eval), Phase 4 (doctor alert screen) and Phase 5 (dashboard and safe failure). After pulling Phase 5, existing databases are upgraded in place on startup (new `message.label` column and indexes); `make seed` also works. Eval, doctor screen and dashboard come in later phases (see `PLAN.md`). After pulling Phase 2, run `make install` again (adds rapidfuzz and PyYAML).

## Decisions so far

- **LLM is optional and local (Ollama), off by default.** `LLM_PROVIDER=ollama | none` (default `none`). To turn it on: `ollama pull qwen2.5:7b`, then `cp .env.example .env` and set `LLM_PROVIDER=ollama` (`make run` loads `.env`). `OLLAMA_URL` defaults to `http://localhost:11434`, `OLLAMA_MODEL` to `qwen2.5:7b`. No API SDK: `app/bot/llm.py` posts to `/api/chat` with httpx (`stream: false`, `format: "json"`, temperature 0, `keep_alive: "30m"`, 10 s timeout, no retry). The system prompt lists the six labels, says the reply may be English, Hinglish or mixed, has six examples (one with a negation), and asks for `{"label", "reason"}` JSON only. Invalid JSON or an unknown label counts as `unclear`.
- **The LLM only classifies, and only when the rules say `unclear`.** Its `reason` is stored on the flag for the doctor; the patient only ever gets fixed templates.
- **Safe failure.** Timeout, connection error, HTTP error or the kill switch: the rules result stands, `SystemEvent(llm_down)` is written once, and `llm_recovered` is written on the next success. Invalid output also falls back (no `llm_down`, since Ollama did answer). While the LLM is down or killed, every flag the bot creates gets `source=rules_only`, including flags the rules made on their own. "Down" lives in the database (an unresolved `llm_down`), so it survives restarts.
- **Health and warm-up** (`app/health.py`): `llm_ok()` checks `GET /api/tags` for the model and records down/recovered. On startup a daemon thread runs `llm_ok()` and one dummy classify call to load the model; startup never waits for it. That one call has a 60 s timeout because loading a 7B model from disk can take ~10 s.
- **Kill switch:** `POST /api/admin/llm-toggle` flips it. On: every LLM call fails at once and an `llm_down` event is written. Off: Ollama is re-checked. The switch is in memory and resets on restart.
- **English and Hinglish are equal.** `Patient.language` is `en` or `hinglish`. Every template in `app/bot/messages.py`, including the quick-reply buttons, has both versions. The chat page has a language switch that updates the patient's saved language.
- **Rules (Phase 2).** `app/bot/rules.yaml` has `en` and `hinglish` phrases per label plus negations; both lists are checked on every message. `app/bot/rules.py` normalises (lowercase, strip punctuation, collapse repeated letters, map Hinglish spellings such as chakkar/chakkr/chakar, dawai/dawa/davai, pet/pait kharab), splits clauses at punctuation and at but/lekin/magar/par, and fuzzy-matches with rapidfuzz at 85. Guards against false matches: phrases of 4 letters or fewer must match exactly ("pain" vs "paint"); every fuzzy-matched word must start with the same letter ("nahi" vs "sahi"); a phrase with a negation word only matches where that word appears. If several labels match, priority is red_flag > stopped > asked_human > missed > ok, and the longest matched phrase is the reason.
- **Negation** cancels a match it overlaps (the negation phrase list) or that has a cue next to it in the same clause: English cue up to 3 words before ("not dizzy"), Hinglish "nahi" up to 2 words after ("chakkar nahi aa raha"). Phrases that already contain a negation word ("not feeling well", "dard kam nahi ho raha", "koi problem nahi") are never cancelled. A negated symptom with nothing else becomes `unclear`, not `ok`, so the bot asks to clarify rather than assume. Known gap: "dard nahi ja raha" style phrasing is only caught where it is listed.
- **Reply pipeline** (`app/bot/handler.py`): STOP (any case, punctuation ignored) opts out and confirms. Buttons: "Going well" = ok, "I missed a few days" = missed, "I am having a problem" = follow-up question; a reply of exactly 1, 2 or 3 right after it means mild (no flag), worried (`red_flag`) or talk to doctor (`asked_human`). Other text goes through `classify.py`: rules, then the LLM only if unclear and `LLM_PROVIDER=ollama`. red_flag / stopped / asked_human create an open `Flag` (`source=rules`, `reason` = the matched phrase) and get the "doctor has been told" template. unclear gets the clarifying template once per check-in, after that "Thanks, noted".
- **"Doctor has been told" includes "If it feels urgent, call 112 or go to the nearest hospital."** This is emergency signposting, not medical advice; remove it in `messages.py` if unwanted.
- **Quiet hours and consent apply to check-ins the bot starts.** A patient who writes in (even at 23:00, or without consent for check-ins) still gets the fixed reply and a flag if needed, so a red flag is never sat on.
- **Two missed check-ins in a row create a `no_reply` flag.** `scheduler.sweep()` marks a sent check-in `missed` after 24 h without a reply, then flags a prescription whose last two answered-or-missed check-ins are both missed (one flag per streak). It runs on app startup and before every check-in send (the demo's scheduler tick).
- **Demo shortcut:** "Send next check-in" sends the next scheduled check-in right away, even if its due date has not arrived yet. Consent, opt-out and quiet hours are still enforced. A blocked send returns HTTP 409 with a reason.
- **Time:** all timestamps are naive IST (Asia/Kolkata) datetimes.
- **Seed** (`app/seed.py`, deterministic): 15 English and 15 Hinglish patients, fake masked numbers (`+91 98xxx xx210`), plans named only "Plan A/B/C", no medicine names, and 8 historical flags (4 open, 4 actioned: 2 real, 2 false alarms; sources rules, rules_only and llm; one no_reply). Each rule flag's reason is what the rules really match in that seeded reply; the one LLM flag has a mock reason and a reply the rules call unclear. Two patients have no consent and two have opted out, so the blocks can be shown. A reply is only marked missed once it is more than 24 h overdue.
- An inbound reply links to the latest check-in still waiting for a reply, which then moves to `replied`.
- **Eval (Phase 3).** `eval/eval.csv` has 40 hand-reviewed rows (en 13, hinglish 13, mixed 14; 30 dev, 10 holdout; 16 red_flag/stopped, 16 ok/missed, 8 ambiguous labelled `unclear`). `eval/run_eval.py` runs `rules_only` and `rules_plus_ollama` (the production path, real local Ollama; reported as `not_available` if Ollama or the model is missing, or with `--no-llm`). A "flag" is red_flag, stopped or asked_human. Reported per mode for all, dev, holdout, en, hinglish, mixed: precision, recall, `false_alarm_share` = FP / (TP + FP) = 1 - precision, `false_positive_rate` = FP / (FP + TN), label accuracy, a 6x6 confusion matrix, and median LLM latency (warm-up excluded). Formulas are printed with the table and stored in `results.json`, along with every row's prediction. The rules were not changed after seeing the eval rows. The holdout is 10 rows, so one row moves recall there by 0.25.
- **Doctor screen (Phase 4, `/doctor`).** Open flags are listed most urgent first (red flag, asked for a doctor, stopped, no reply), newest first within each. One screen per flag: category badge, a `rules-only` badge when the flag was made while the LLM was down or off, patient, masked phone, plan and plan day when flagged, the reply in large type, why it was flagged (the rule phrase, the LLM reason or the follow-up answer), a suggested next step ("Call him today" for red flag, stopped and asked for a doctor; "Check in by message" for no reply), three buttons and the last 3 messages up to the flag. Called = `called` + `real`, Messaged = `messaged` + `real`, False alarm = no action + `false_alarm`. Saving sets `actioned_at`, so time to action = `actioned_at - created_at`. A flag can only be actioned once (a second save returns 409). On a phone the list and the flag are separate screens with a back button. The doctor is not identified (no login in this demo).
- **Dashboard (Phase 5, `/dashboard`).** System health banner (red if the LLM or sender is down, amber if the LLM is not enabled, green otherwise) with the last 5 system events, refreshed every 5 s. KPI tiles: reply rate (replied / sent check-ins), adherence (replies labelled ok / all patient replies, STOP not counted), open and actioned flags, real vs false alarm, false alarm share (false alarms / actioned flags), median time from flag to action. Chart.js (CDN) stacked bars of check-ins per week for the last 4 weeks (replied, missed, awaiting); if the CDN is unreachable a small table shows instead. Eval card from `eval/results.json`: rules-only vs rules+Ollama, overall, per language and holdout (marked "rough, only 10 rows"), plus median LLM latency; "Run make eval" if the file is missing. Demo controls: Kill/Restore LLM and Fail/Restore sends.
- **KPIs are cached 30 s in memory,** and the cache is cleared whenever a check-in is sent, a reply comes in or a doctor acts, so the demo numbers move at once. Adherence needs each reply's label, so inbound messages now store one (`message.label`: ok, missed, red_flag, stopped, asked_human, unclear, problem, mild, opted_out).
- **Safe failure for sends.** `POST /api/admin/send-fail-toggle` makes the mock sender fail. A check-in send then tries twice (1 retry), writes `SystemEvent(send_failed)`, returns HTTP 503 and the check-in stays scheduled. Turning it off resolves those events and writes `send_recovered`. Bot replies to patients are not affected by the switch, so flags and "doctor has been told" still work while sends fail. The switch is in memory.
- **`GET /api/health` re-checks Ollama** (at most every 10 s, only when enabled and not killed), so the banner turns green again on its own after Ollama comes back.

## API (so far)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/patients`, `/api/patients/{id}` | patient list / detail (plan, next check-in, quick replies) |
| GET | `/api/patients/{id}/messages` | chat thread |
| POST | `/api/patients/{id}/language` | `{language: "en"\|"hinglish"}` |
| POST | `/api/patients/{id}/checkin/send` | send next check-in (409 + reason if blocked) |
| GET | `/api/kpis` | dashboard KPIs (cached 30 s) |
| GET | `/api/health` | `{llm: ok\|down\|not_enabled, sender: ok\|down, last_events: [5]}` |
| GET | `/api/eval/latest` | `eval/results.json` without per-row detail, or `{available: false, message: "Run make eval"}` |
| POST | `/api/admin/send-fail-toggle` | demo: check-in sends fail (1 retry, then `send_failed`); off writes `send_recovered` |
| POST | `/api/admin/llm-toggle` | demo LLM kill switch; returns `{llm_killed, llm: ok\|down\|not_enabled}` |
| GET | `/api/flags?status=open\|actioned` | flags for the doctor screen (urgent first when open) |
| GET | `/api/flags/{id}` | one flag: patient, plan day, reply, why, next step, last 3 messages |
| POST | `/api/flags/{id}/action` | `{action_type: called\|messaged\|null, outcome: real\|false_alarm}`; sets `actioned_at` |
| POST | `/api/webhook/reply` | `{patient_id, text}`: simulated inbound WhatsApp message; returns `label`, `reason`, `source`, `flag_id` and the bot reply |
