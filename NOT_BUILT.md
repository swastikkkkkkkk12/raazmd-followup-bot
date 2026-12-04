# Not built, and known limits

An honest list of what this demo does not do, and where it is wrong today.

## Known rule bugs (left as they are on purpose)

The rules cancel a symptom only when a negation word is close to it (English cues up to 3 words
before, "nahi" up to 2 words after). Replies that say a symptom is *gone* still get flagged:

- **"I stopped feeling dizzy yesterday, much better now"** → red_flag on "feeling dizzy". "stopped"
  is read as part of the sentence, not as "the dizziness stopped". (In the eval as "i stopped
  feeling dizzy", a false alarm.)
- **"pehle chakkar aata tha, ab nahi aata"** → red_flag on "chakkar"; "nahi" is too far away.
  (In the eval holdout, a false alarm.)

Both are in the seed data as actioned false alarms, so they show on the doctor screen and in the
dashboard's false alarm share. The rules were not tuned after seeing the eval rows, so the eval
numbers stay honest. A fix (past-tense / "ab nahi" patterns, or sending such replies to the LLM)
should be measured on the eval set first. Smaller gap: "dard nahi ja raha" style phrasing is
caught only where it is listed.

## LLM mistakes in the eval (rules + Ollama, qwen2.5:7b)

The LLM only sees the replies the rules call unclear. In `eval/results.json` it got three of
those wrong in a way that changes whether a flag is raised:

- **Missed:** "kal se nahi khayi, mann nahi kiya" (should be `stopped`) → `missed`, so no flag.
  This is the only red-flag/stopped reply the rules + Ollama mode missed (recall 0.94).
- **False alarm:** "dawai ka taste weird hai" (should be `unclear`) → red_flag.
- **False alarm:** "feeling low energy, pata nahi dawai se hai ya nahi" (should be `unclear`) → red_flag.

It also labelled "feeling a bit tired today" (`unclear`) as `ok`, and the rules did the same with
"theek hi hai, kuch khaas fark nahi". Neither changes flagging, but no clarifying question would
be sent.

## The eval is small

40 hand-labelled rows (30 dev, 10 holdout), labelled by one person, not doctors. PLAN.md asked for
50 rows (35 / 15). **The 10-row holdout is rough:** one row moves holdout recall by 0.25, so the
holdout numbers are a sanity check, not a measurement. Treat all the numbers as directional.

## Not built

- **No real WhatsApp.** The sender is a mock that never leaves the machine. No WhatsApp Business
  API, no approved templates, no delivery or read receipts, no webhook signature check. The
  "send failure" is a demo switch.
- **No auth.** Anyone who can open localhost can see the doctor screen and the demo controls. The
  doctor who acted is not recorded, and there is no audit log.
- **No medical advice, by design.** The bot never gives dosing, diagnosis or treatment advice. It
  only sends fixed templates; the "doctor has been told" message points to 112 / the nearest
  hospital if it feels urgent. The LLM only picks a label.
- **No real scheduler.** "Send next check-in" sends at once (consent, opt-out and quiet hours are
  still enforced); the missed-check-in sweep runs on startup and before each send.
- **Demo-grade storage.** SQLite, no encryption at rest, no migrations beyond small in-place column
  adds. Demo switches (Kill LLM, Fail sends) and the KPI cache live in memory and reset on restart.
- **Mock data only.** Patients, numbers and plans are invented. Phone numbers are stored masked.
- **Fonts and charts load from CDNs** (Inter, Chart.js). Offline, the page falls back to the system
  font and a plain table instead of the chart.
