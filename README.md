# RaazMD follow-up bot (localhost demo, mock data)

A WhatsApp-style bot that checks in with patients on day 2, 7, 14 and at refill after a doctor approves a prescription. Every patient, number and message is **mock data**. There is no real WhatsApp API.

## How to run

```sh
make install   # creates .venv and installs requirements (Python 3.11+)
make seed      # resets raaz.db: 30 mock patients, 14 days of history
make run       # http://localhost:8000  (chat page: /chat)
make test      # pytest
make check     # pytest on a throwaway DB, ends with one PASS/FAIL line
```

Check-ins are blocked during quiet hours (22:00 to 08:00 IST), as designed. To demo at night, pin the clock: `RAAZ_FAKE_TIME=14:00 make run`.

## Status

Built so far: Phase 0 (skeleton), Phase 1 (core loop and seed data) and Phase 2 (rules, reply pipeline, flags, opt-out). Eval, doctor screen and dashboard come in later phases (see `PLAN.md`). After pulling Phase 2, run `make install` again (adds rapidfuzz and PyYAML).

## Decisions so far

- **No LLM yet.** `app/bot/llm.py` is a stub that returns `{"label": "unclear", "reason": "llm not enabled"}`. No API SDK is installed.
- **English and Hinglish are equal.** `Patient.language` is `en` or `hinglish`. Every template in `app/bot/messages.py`, including the quick-reply buttons, has both versions. The chat page has a language switch that updates the patient's saved language.
- **Rules (Phase 2).** `app/bot/rules.yaml` has `en` and `hinglish` phrases per label plus negations; both lists are checked on every message. `app/bot/rules.py` normalises (lowercase, strip punctuation, collapse repeated letters, map Hinglish spellings such as chakkar/chakkr/chakar, dawai/dawa/davai, pet/pait kharab), splits clauses at punctuation and at but/lekin/magar/par, and fuzzy-matches with rapidfuzz at 85. Guards against false matches: phrases of 4 letters or fewer must match exactly ("pain" vs "paint"); every fuzzy-matched word must start with the same letter ("nahi" vs "sahi"); a phrase with a negation word only matches where that word appears. If several labels match, priority is red_flag > stopped > asked_human > missed > ok, and the longest matched phrase is the reason.
- **Negation** cancels a match it overlaps (the negation phrase list) or that has a cue next to it in the same clause: English cue up to 3 words before ("not dizzy"), Hinglish "nahi" up to 2 words after ("chakkar nahi aa raha"). Phrases that already contain a negation word ("not feeling well", "dard kam nahi ho raha", "koi problem nahi") are never cancelled. A negated symptom with nothing else becomes `unclear`, not `ok`, so the bot asks to clarify rather than assume. Known gap: "dard nahi ja raha" style phrasing is only caught where it is listed.
- **Reply pipeline** (`app/bot/handler.py`): STOP (any case, punctuation ignored) opts out and confirms. Buttons: "Going well" = ok, "I missed a few days" = missed, "I am having a problem" = follow-up question; a reply of exactly 1, 2 or 3 right after it means mild (no flag), worried (`red_flag`) or talk to doctor (`asked_human`). Other text goes through `classify.py`: rules, then the LLM only if unclear and `LLM_PROVIDER` is not `none` (skipped now). red_flag / stopped / asked_human create an open `Flag` (`source=rules`, `reason` = the matched phrase) and get the "doctor has been told" template. unclear gets the clarifying template once per check-in, after that "Thanks, noted".
- **"Doctor has been told" includes "If it feels urgent, call 112 or go to the nearest hospital."** This is emergency signposting, not medical advice; remove it in `messages.py` if unwanted.
- **Quiet hours and consent apply to check-ins the bot starts.** A patient who writes in (even at 23:00, or without consent for check-ins) still gets the fixed reply and a flag if needed, so a red flag is never sat on.
- **Two missed check-ins in a row create a `no_reply` flag.** `scheduler.sweep()` marks a sent check-in `missed` after 24 h without a reply, then flags a prescription whose last two answered-or-missed check-ins are both missed (one flag per streak). It runs on app startup and before every check-in send (the demo's scheduler tick).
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
| POST | `/api/webhook/reply` | `{patient_id, text}`: simulated inbound WhatsApp message; returns `label`, `reason`, `source`, `flag_id` and the bot reply |
