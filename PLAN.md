# RaazMD post-prescription follow-up bot: build plan for Claude Code

Paste this whole file into Claude Code as the first message (or save it as `PLAN.md` and say "Read PLAN.md and build it phase by phase"). Do not ask questions; make reasonable decisions and note them in `README.md`.

## Goal

A localhost demo for a hiring assignment at RaazMD (men's health, India). After a doctor approves a prescription, a WhatsApp-style bot checks in with the patient on day 2, 7, 14 and at refill. It spots red flags in his replies (side effects, stopped the medicine, silence) and alerts the doctor. The team sees KPIs and live system alerts on a dashboard.

Everything is **mock data**. No real WhatsApp API, no real patients. Label mock data as mock in the UI.

The three things that must stand out:
- **A. Measured red-flag detector.** An eval set with precision, recall and false-alarm rate, shown on the dashboard.
- **B. Doctor alert readable in 10 seconds.** One screen, three buttons, time-to-action logged.
- **C. Safe failure.** If the sender fails (or the LLM, when enabled), the bot keeps working on rules and the dashboard shows an alert.

## Current status of the LLM: undecided, build without it first

Build phases 0 to 5 with `LLM_PROVIDER=none`. The LLM is added later by filling in `app/bot/llm.py` only. Until then `llm.py` is a stub that returns `{"label": "unclear", "reason": "llm not enabled"}` and no API SDK is installed. Everything else (pipeline, dashboard, fallback, eval) is written so it works the same once the LLM is enabled.

## Languages: English and Hinglish equally

The bot must understand English and Hinglish equally, including mixed sentences like "side effect ho raha hai, feeling dizzy". Do not detect the language; run one combined rule set on every message. The bot replies in the patient's saved language (`en` or `hinglish`).

## Hard rules (check these at the end)

1. The LLM only **classifies** a patient reply into a JSON label. It never writes text the patient sees. All patient-facing messages are fixed templates in `app/bot/messages.py`.
2. The bot never gives medical, dosing or diagnosis advice.
3. No medicine names anywhere in patient messages, seed data or the UI. Plans are called "Plan A", "Plan B". Add a test that greps the repo's messages and seed data for a blocklist of common medicine names.
4. Patient phone numbers are stored masked only (e.g. `+91 98xxx xx210`). The seed data uses fake numbers.
5. Consent flag, `STOP` opt-out, and quiet hours (no check-ins sent 22:00 to 08:00) must work.
6. The English and Hinglish rules are written from the plain list in Phase 2 and are not tuned against the eval holdout rows.

## Stack (no build step, keep it fast)

- Python 3.11+, FastAPI, SQLite via SQLModel, Jinja2 templates, vanilla JS, Chart.js from CDN. **No React.**
- LLM (added later, not in phases 0 to 5): when enabled, use the Anthropic API via the official `anthropic` Python SDK. Key from `ANTHROPIC_API_KEY` in `.env` (gitignored; add `.env.example`). Model from env var `LLM_MODEL`, default `claude-haiku-5-5`. `LLM_PROVIDER` = `anthropic` | `none`; **default is `none`**. Timeout 5 seconds, max 1 retry. Keep `llm.py` behind a small interface. Do **not** build an Ollama provider.
- When the LLM is added, its system prompt lists the six allowed labels (`red_flag`, `stopped`, `asked_human`, `ok`, `missed`, `unclear`), says the reply may be English or Hinglish or a mix, and requires JSON only. Mock data only, so no real patient text is sent to the API.
- pytest for tests. One `Makefile` with `make run`, `make seed`, `make eval`, `make test`.

## Folder layout

```
raaz-followup/
  app/
    main.py            # FastAPI app, mounts routers and templates
    db.py              # engine, session
    models.py          # tables below
    seed.py            # 30 mock patients, 14 days of history
    scheduler.py       # decides which check-ins are due; respects quiet hours
    health.py          # llm_ok(), sender_ok(), writes system_events
    bot/
      messages.py      # all patient-facing templates (EN + Hinglish)
      rules.yaml       # en + hinglish phrases per label, negations
      rules.py         # normalise, fuzzy match, returns label + matched phrase
      llm.py           # provider wrapper, strict JSON output, timeout
      classify.py      # rules first, LLM only for ambiguous, fallback
      handler.py       # handle_reply(): the whole reply pipeline
    api/
      patients.py  flags.py  kpis.py  admin.py
    templates/
      chat.html  doctor.html  dashboard.html  base.html
    static/ app.css  chat.js  doctor.js  dashboard.js
  eval/
    eval.csv           # text,label,lang,split   (split = dev | holdout)
    run_eval.py        # writes eval/results.json
  tests/
  README.md  ARCHITECTURE.md  NOT_BUILT.md  DEMO_SCRIPT.md  Makefile
```

## Data model (SQLModel tables)

- `Patient`: id, name, phone_masked, language (`en`|`hinglish`), consent (bool), opted_out (bool), quiet_start, quiet_end
- `Prescription`: id, patient_id, plan_name, approved_at, days_supply, approved_by
- `Checkin`: id, prescription_id, day_offset (2, 7, 14, refill), status (`scheduled`|`sent`|`replied`|`missed`), sent_at, replied_at
- `Message`: id, patient_id, checkin_id (nullable), direction (`out`|`in`), body, created_at
- `Flag`: id, patient_id, message_id (nullable), category (`red_flag`|`stopped`|`no_reply`|`asked_human`), source (`rules`|`llm`|`rules_only`), reason, status (`open`|`actioned`), outcome (`real`|`false_alarm`|null), action_type (`called`|`messaged`|null), created_at, actioned_at
- `SystemEvent`: id, kind (`llm_down`|`send_failed`|`llm_recovered`), detail, created_at, resolved (bool)

## API

- `POST /api/patients/{id}/checkin/send`: send the next due check-in (respects consent, opt-out, quiet hours)
- `POST /api/webhook/reply`: body `{patient_id, text}`. Simulates an inbound WhatsApp message and runs `handle_reply()`
- `GET /api/patients/{id}/messages`
- `GET /api/flags?status=open`
- `POST /api/flags/{id}/action`: body `{action_type, outcome}`. Sets `actioned_at`
- `GET /api/kpis`
- `GET /api/health`: `{llm: ok|down, sender: ok|down, last_events: [...]}`
- `POST /api/admin/llm-toggle`: demo kill switch that makes the LLM call fail
- `GET /api/eval/latest`: contents of `eval/results.json`

## Reply pipeline (`handle_reply`)

1. Save the inbound message. If the text is `STOP`, set `opted_out`, send the opt-out template, stop.
2. Quick-reply buttons map straight to labels: "Going well" = ok, "I missed a few days" = missed, "I am having a problem" = ask the follow-up template (reply 1 mild, 2 worried, 3 talk to doctor). Reply 2 or 3 creates a flag.
3. Free text: run `rules.classify(text)` first. Rules live in `rules.yaml`; every rule has `en` and `hinglish` phrases and both are checked on every message. Cover at least: dizziness (chakkar), stomach upset (pet kharab), pain (dard), rash or itching, stopped the medicine (dawai band kar di), missed doses, "want to talk to a doctor", and "all good". Normalise text first (lowercase, strip punctuation, collapse repeated letters, map common Hinglish spellings such as chakkar/chakkr/chakar, dawai/dawa/davai) and fuzzy-match with rapidfuzz (threshold about 85). A negation list in both languages cancels a match ("no pain", "not dizzy", "dard nahi", "koi problem nahi", "chakkar nahi aa raha"). Return `red_flag | stopped | asked_human | ok | missed | unclear` plus the matched phrase.
4. If the label is `unclear` and the LLM is enabled, call `llm.classify(text)`. The prompt asks for strict JSON `{"label": "...", "reason": "..."}` with the six allowed labels. Validate the JSON; anything invalid becomes `unclear`. With `LLM_PROVIDER=none` this step is skipped.
5. If the LLM call fails or times out, write a `SystemEvent(llm_down)` and continue with the rules result. Any flag created gets `source = rules_only`.
6. If the label is `red_flag`, `stopped` or `asked_human`, create a `Flag` and send the "your doctor has been told" template. If `unclear`, send the clarifying template once.
7. Scheduler rule: two consecutive `missed` check-ins create a `no_reply` flag.

## Phases (follow in order, commit after each, run the acceptance check before moving on)

### Phase 0: skeleton (30 min)
Create the folder layout, `Makefile`, FastAPI app that serves a placeholder page, SQLite tables created on startup.
**Check:** `make run` opens a page with no errors.

### Phase 1: core loop and seed data (1.5 h)
Models, `seed.py` (30 patients, about half `en` and half `hinglish`, 14 days of history with check-ins sent, replied or missed; **no flags yet**), the send and webhook endpoints, `chat.html` as a phone-style chat page with a patient picker, a language switch and quick-reply buttons. No classification yet: quick replies and free text are stored and answered with a fixed acknowledgement template in the patient's language (mark `TODO(phase2)` where classification plugs in). `messages.py` has both language versions of every template.
**Check:** pick a patient, receive the day 7 check-in, tap "Going well", see it logged in the DB; repeat for a Hinglish patient.

### Phase 2: rules, LLM wrapper, pipeline (1.5 h)
`rules.yaml` and `rules.py`, `classify.py`, `handler.py`, the real reply pipeline, opt-out, consent, quiet hours. `llm.py` stays the stub for now (the `anthropic` provider is filled in later, once the LLM is decided).
**Check:** pytest passes for 30 or more rule cases (about a third English, a third Hinglish, a third mixed or misspelled, plus negations), STOP works, a red-flag reply creates an open flag.

### Phase 3: eval (1 h)
Create `eval/eval.csv` with **50 rows**: about 20 red flag or stopped, 20 ok or missed, 10 ambiguous; split roughly evenly across English, Hinglish and mixed (`lang` column: `en`, `hinglish`, `mixed`); `split` column with 35 `dev` and 15 `holdout`. Draft them, then print the file and tell me to review the labels by hand. `run_eval.py` runs rules-only (and rules+LLM when the LLM is enabled) and writes precision, recall, false-alarm rate and a confusion matrix per mode, **per language group** and on the holdout rows too, to `eval/results.json`. With the LLM disabled, the dashboard eval card says "LLM: not enabled" instead of hiding it.
**Check:** `make eval` prints a results table and writes the JSON.

### Phase 4: doctor alert screen (1 h)
Also add about 8 historical flags to the seed (a mix of real and false alarms, some actioned, some open). `doctor.html`: list of open flags; each opens one screen with patient and plan day, his reply, why it was flagged (rule name or LLM reason, with a `rules-only` badge if relevant), the last 3 messages, a suggested next step ("Call him today" or "Check in by message"), and three buttons: Called, Messaged, False alarm. Saving sets `actioned_at`.
**Check:** a doctor can read and act in about 10 seconds; the action shows in the DB.

### Phase 5: dashboard and safe failure (1.5 h)
`dashboard.html`: KPI tiles (reply rate, adherence, open flags, real vs false alarm, false-alarm rate, median time from flag to action), a Chart.js trend of check-ins by week, the eval card from `results.json`, and a red banner when `/api/health` reports anything down. Add a "send failed" simulation (always) and the admin LLM kill switch (meaningful only once the LLM is enabled; with `none`, the health panel shows "LLM: not enabled").
**Check:** simulate a send failure and see a banner on the dashboard with a retry; once the LLM is enabled, turn it off, send a red-flag reply, and see a flag with `rules-only` plus a banner.

### Phase 6: polish and story (1 h)
Consistent CSS (teal `#0F5C5A`, amber `#9A4A06`, Inter font), empty states, a visible "mock data" tag. Write `ARCHITECTURE.md` (a mermaid diagram of patient, WhatsApp API, FastAPI, scheduler, classifier, DB, doctor view, dashboard; what is stored; how load time stays low: indexes, cached KPIs, async LLM with timeout; the production plan for encryption at rest, consent logs, and a real WhatsApp Business API with approved templates). Write `NOT_BUILT.md` (5 honest lines on what is skipped and why). Write `DEMO_SCRIPT.md` (a 4-minute click path, below). Update `README.md` with run steps.

## Demo click path (for `DEMO_SCRIPT.md`)

1. Dashboard: show KPIs and the eval card ("precision X, false-alarm rate Y on 15 holdout replies").
2. Chat: day 7 check-in, tap "I am having a problem", reply 3.
3. Doctor screen: the new flag, read it, tap Called.
4. Dashboard: time-to-action updates.
5. Safe failure: simulate a send failure and show the dashboard banner. Send a Hinglish reply "chakkar aa raha hai" and an English one "feeling dizzy": both flag. (Once the LLM is enabled: kill switch, the flag still appears as `rules-only`, banner shows.)
6. Close with the `NOT_BUILT.md` page.

## Final checklist (run before saying done)

- [ ] `make test` passes, including the medicine-name blocklist test
- [ ] `make seed && make run` works from a clean clone
- [ ] `make eval` output matches what the dashboard shows
- [ ] No patient-facing text comes from the LLM
- [ ] README has a screenshot-free "how to run" in under 6 lines
- [ ] Every page works on a 390px wide screen