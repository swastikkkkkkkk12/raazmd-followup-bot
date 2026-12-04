# RaazMD follow-up bot (localhost demo, mock data)

A WhatsApp-style bot that checks in with patients on day 2, 7, 14 and at refill after a doctor approves a prescription. Every patient, number and message is **mock data**. There is no real WhatsApp API.

## How to run

```sh
make install   # creates .venv and installs requirements (Python 3.11+)
make seed      # resets raaz.db: 30 mock patients, 14 days of history
make run       # http://localhost:8000  (chat page: /chat)
make test      # pytest
```

Check-ins are blocked during quiet hours (22:00 to 08:00 IST), as designed. To demo at night, pin the clock: `RAAZ_FAKE_TIME=14:00 make run`.

## Status

Built so far: Phase 0 (skeleton) and Phase 1 (core loop and seed data). Classification, flags, eval, doctor screen and dashboard come in later phases (see `PLAN.md`).

## Decisions so far

- **No LLM yet.** `app/bot/llm.py` is a stub that returns `{"label": "unclear", "reason": "llm not enabled"}`. No API SDK is installed.
- **English and Hinglish are equal.** `Patient.language` is `en` or `hinglish`. Every template in `app/bot/messages.py`, including the quick-reply buttons, has both versions. The chat page has a language switch that updates the patient's saved language.
- **Phase 1 replies are not classified.** Quick replies get a fixed acknowledgement and free text gets "Thanks, noted", in the patient's language. Button text in either language is recognised. `TODO(phase2)` in `app/bot/handler.py` marks where classification goes.
- **Demo shortcut:** "Send next check-in" sends the next scheduled check-in right away, even if its due date has not arrived yet. Consent, opt-out and quiet hours are still enforced. A blocked send returns HTTP 409 with a reason.
- **Time:** all timestamps are naive IST (Asia/Kolkata) datetimes.
- **Seed** (`app/seed.py`, deterministic): 15 English and 15 Hinglish patients, fake masked numbers (`+91 98xxx xx210`), plans named only "Plan A/B/C", no medicine names, no flags. Two patients have no consent and two have opted out, so the blocks can be shown. A reply is only marked missed once it is more than 24 h overdue.
- An inbound reply links to the latest check-in still waiting for a reply, which then moves to `replied`.

## API (so far)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/patients`, `/api/patients/{id}` | patient list / detail (plan, next check-in, quick replies) |
| GET | `/api/patients/{id}/messages` | chat thread |
| POST | `/api/patients/{id}/language` | `{language: "en"\|"hinglish"}` |
| POST | `/api/patients/{id}/checkin/send` | send next check-in (409 + reason if blocked) |
| POST | `/api/webhook/reply` | `{patient_id, text}`: simulated inbound WhatsApp message |
