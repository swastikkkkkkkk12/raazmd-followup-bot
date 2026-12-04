# RaazMD follow-up bot (localhost demo, mock data)

A WhatsApp-style bot that checks in with patients on day 2, 7, 14 and at refill after a doctor approves a prescription. Every patient, number and message is **mock data**. There is no real WhatsApp API.

## Quick start

```sh
make install   # .venv + requirements (Python 3.11+)
make seed      # reset raaz.db: 30 mock patients, 14 days of history, 14 flags
make run       # http://localhost:8000  ->  /chat, /doctor, /dashboard
make test      # pytest  (make check: same on a throwaway DB, one PASS/FAIL line)
make eval      # eval/eval.csv -> results table + eval/results.json (uses local Ollama if running)
```

Check-ins are blocked during quiet hours (22:00 to 08:00 IST), as designed. To demo at night, pin
the clock: `RAAZ_FAKE_TIME=14:00 make run`.

## Docs

- [ARCHITECTURE.md](ARCHITECTURE.md): the pipeline diagram, what runs where, the production plan.
- [DEMO_SCRIPT.md](DEMO_SCRIPT.md): a 4-minute click path with the exact messages to type.
- [NOT_BUILT.md](NOT_BUILT.md): what is skipped and the known rule and LLM mistakes.

## Environment variables

All optional. Copy `.env.example` to `.env`; `make run` and `make eval` load it.

| Variable | Default | What it does |
|---|---|---|
| `LLM_PROVIDER` | `none` | `ollama` turns on the optional LLM classifier (only for replies the rules call unclear); `none` = rules only |
| `OLLAMA_URL` | `http://localhost:11434` | where Ollama runs |
| `OLLAMA_MODEL` | `qwen2.5:7b` | model to use (`ollama pull qwen2.5:7b`) |
| `DATABASE_URL` | `sqlite:///./raaz.db` | database file (`make check` uses a throwaway one) |
| `RAAZ_FAKE_TIME` | unset | `HH:MM` pins the clock (IST) for demos outside quiet hours |

## Status

All phases in `PLAN.md` are built: skeleton, core loop and seed data, rules and reply pipeline,
the optional Ollama classifier, eval, doctor alert screen, dashboard and safe failure, and the
polish and docs. Existing databases are upgraded in place on startup (new columns and indexes);
`make seed` also works.

## Decisions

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
- **Seed** (`app/seed.py`, deterministic): 15 English and 15 Hinglish patients, fake masked numbers (`+91 98xxx xx210`), plans named only "Plan A/B/C", no medicine names, and 14 historical flags for an English and Hinglish demo: 12 on patient messages (6 English from `en` patients, 6 Hinglish or mixed) and 2 English no_reply. 8 open (the first a doctor sees is an English red flag); 6 actioned over the last 7 days, 3 real and 3 false alarms, each with Called or Messaged. Two of the false alarms are real rule mistakes on negations ("I stopped feeling dizzy yesterday, much better now", "pehle chakkar aata tha, ab nahi aata"; see NOT_BUILT.md); the third is an LLM flag on a general diet question. Each rules / rules_only flag's category and phrase is checked against `rules.classify` when seeding; the LLM flag is a reply the rules call unclear, with a mock reason. Every flag has 2 earlier messages in the patient's language. The doctor screen lists open flags, then an Actioned section with the action and a Real / False alarm chip; the dashboard shows the false alarm share as "3 of 6 actioned flags = 50%" (false alarms / actioned flags with an outcome). The five patients `DEMO_SCRIPT.md` raises flags for live (`DEMO_PATIENT_IDS` in `seed.py`) never get a seeded flag. Two patients have no consent and two have opted out, so the blocks can be shown. A reply is only marked missed once it is more than 24 h overdue.
- An inbound reply links to the latest check-in still waiting for a reply, which then moves to `replied`.
- **Eval (Phase 3).** `eval/eval.csv` has 40 hand-reviewed rows (en 13, hinglish 13, mixed 14; 30 dev, 10 holdout; 16 red_flag/stopped, 16 ok/missed, 8 ambiguous labelled `unclear`). `eval/run_eval.py` runs `rules_only` and `rules_plus_ollama` (the production path, real local Ollama; reported as `not_available` if Ollama or the model is missing, or with `--no-llm`). A "flag" is red_flag, stopped or asked_human. Reported per mode for all, dev, holdout, en, hinglish, mixed: precision, recall, `false_alarm_share` = FP / (TP + FP) = 1 - precision, `false_positive_rate` = FP / (FP + TN), label accuracy, a 6x6 confusion matrix, and median LLM latency (warm-up excluded). Formulas are printed with the table and stored in `results.json`, along with every row's prediction. The rules were not changed after seeing the eval rows. The holdout is 10 rows, so one row moves recall there by 0.25.
- **Doctor screen (Phase 4, `/doctor`).** Open flags are listed most urgent first (red flag, asked for a doctor, stopped, no reply), newest first within each. One screen per flag: category badge, a `rules-only` badge when the flag was made while the LLM was down or off, patient, masked phone, plan and plan day when flagged, the reply in large type, why it was flagged (the rule phrase, the LLM reason or the follow-up answer), a suggested next step ("Call him today" for red flag, stopped and asked for a doctor; "Check in by message" for no reply), three buttons and the last 3 messages up to the flag. Called = `called` + `real`, Messaged = `messaged` + `real`; False alarm then asks "Called or Messaged?" and saves that action + `false_alarm`, so every new action records how the doctor reached the patient. Older false alarms saved with no action stay valid and show "No contact". Saving sets `actioned_at`, so time to action = `actioned_at - created_at`. A flag can only be actioned once (a second save returns 409). On a phone the list and the flag are separate screens with a back button. The doctor is not identified (no login in this demo).
- **Look (Phase 6).** One stylesheet (`app/static/app.css`): teal `#0F5C5A` for primary actions and good states, amber `#9A4A06` for alerts; red only on "red flag" chips, always with the words. Inter from Google Fonts with the system font as fallback (no build step). A shared spacing scale, empty states on every list, and the same nav (Chat, Doctor, Dashboard) on every page. /chat works at 390 px; /doctor and /dashboard are laid out for a laptop and still work on a phone.
- **Dashboard (Phase 5, `/dashboard`).** System health banner (amber alert if the LLM or sender is down, neutral if the LLM is not enabled, teal when all is ok) with the last 5 system events, refreshed every 5 s. KPI tiles: reply rate (replied / sent check-ins), adherence (replies labelled ok / all patient replies, STOP not counted), open flags, flags per day (last 7 days / 7), actioned flags, real vs false alarm, false alarm share (false alarms / actioned flags with an outcome), median time from flag to action. Chart.js (CDN) stacked bars of check-ins per week for the last 4 weeks (replied, missed, awaiting); if the CDN is unreachable a small table shows instead. Eval card from `eval/results.json`: rules-only vs rules+Ollama, overall, per language and holdout (marked "rough, only 10 rows"), plus median LLM latency; "Run make eval" if the file is missing. Demo controls: Kill/Restore LLM and Fail/Restore sends.
- **KPIs are cached 30 s in memory,** and the cache is cleared whenever a check-in is sent, a reply comes in or a doctor acts, so the demo numbers move at once. Adherence needs each reply's label, so inbound messages now store one (`message.label`: ok, missed, red_flag, stopped, asked_human, unclear, problem, mild, opted_out).
- **Safe failure for sends.** `POST /api/admin/send-fail-toggle` makes the mock sender fail. A check-in send then tries twice (1 retry), writes `SystemEvent(send_failed)`, returns HTTP 503 and the check-in stays scheduled. Each patient has at most one open `send_failed` event (it records the patient). Turning the switch off does not resend anything: the dashboard banner keeps saying how many check-ins were not sent and shows **Retry failed sends** (`POST /api/admin/retry-sends`). A retry sends them again (with the usual 1 retry); when none are left it writes `send_recovered`. A later successful send for that patient also clears the failure, and a patient who opted out or has nothing left to send is closed without a resend. The doctor screen shows the same system alert (LLM down, check-ins not sent) at the top, with a link to the dashboard. Bot replies to patients are not affected by the switch, so flags and "doctor has been told" still work while sends fail. The switch is in memory.
- **`GET /api/health` re-checks Ollama** (at most every 10 s, only when enabled and not killed), so the banner turns green again on its own after Ollama comes back.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/patients`, `/api/patients/{id}` | patient list / detail (plan, next check-in, quick replies) |
| GET | `/api/patients/{id}/messages` | chat thread |
| POST | `/api/patients/{id}/language` | `{language: "en"\|"hinglish"}` |
| POST | `/api/patients/{id}/checkin/send` | send next check-in (409 + reason if blocked) |
| GET | `/api/kpis` | dashboard KPIs (cached 30 s), incl. `flags_per_day` (flags in the last 7 days / 7), `flags_today`, `flags_by_day` |
| GET | `/api/health` | `{llm: ok\|down\|not_enabled, sender: ok\|down, failed_sends, last_events: [5]}` |
| GET | `/api/eval/latest` | `eval/results.json` without per-row detail, or `{available: false, message: "Run make eval"}` |
| POST | `/api/admin/send-fail-toggle` | demo: check-in sends fail (1 retry, then `send_failed`); off does not resend |
| POST | `/api/admin/retry-sends` | send every failed check-in again; `{retried, sent, still_failing, results, sender}` |
| POST | `/api/admin/llm-toggle` | demo LLM kill switch; returns `{llm_killed, llm: ok\|down\|not_enabled}` |
| GET | `/api/flags?status=open\|actioned` | flags for the doctor screen (urgent first when open) |
| GET | `/api/flags/{id}` | one flag: patient, plan day, reply, why, next step, last 3 messages |
| POST | `/api/flags/{id}/action` | `{action_type: called\|messaged, outcome: real\|false_alarm}` (any pair; action_type required); sets `actioned_at` |
| POST | `/api/webhook/reply` | `{patient_id, text}`: simulated inbound WhatsApp message; returns `label`, `reason`, `source`, `flag_id` and the bot reply |
