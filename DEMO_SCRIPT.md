# Demo script (about 4 minutes)

Every patient and message is mock data. Patient names below are from `make seed`. The five
patients whose messages raise a flag here never get a seeded flag, so each new flag is easy to spot.

## Before you start (not timed)

```sh
make seed                      # fresh mock data
ollama pull qwen2.5:7b         # for the Kill LLM step (Ollama must be running)
cp .env.example .env           # then set LLM_PROVIDER=ollama in .env; make run loads it
make run                       # http://localhost:8000
```

- Check-ins are blocked 22:00 to 08:00 IST (quiet hours). Outside those hours, start with
  `RAAZ_FAKE_TIME=14:00 make run`.
- Without Ollama (`LLM_PROVIDER=none`), everything works except step 7: the banner says
  "LLM: not enabled" and Kill LLM changes nothing. Say so, and skip to step 8.
- Open three tabs: **/dashboard**, **/chat**, **/doctor**.

## Click path

**1. Dashboard: the numbers (0:00–0:30)**
Open **Dashboard**. Point at Reply rate, Open flags, False alarm share ("3 of 6 actioned flags =
50%") and the **Red-flag detector (eval)** card.
> *Say:* "We measure the red-flag detector. On 40 hand-labelled replies, rules alone catch 44% of
> real flags. Rules plus a local LLM catch 94% at 79% precision. The holdout is only 10 rows, so
> treat it as rough."

**2. Chat: English red flag (0:30–0:55)**
**Chat** → pick **#13 Kunal C. · EN** → **Send next check-in** → type
`I have been feeling dizzy since yesterday` → **Send**.
> *Say:* "A fixed check-in goes out. The patient's free text hits the rules, matches 'feeling
> dizzy', and the bot replies with a fixed template: your doctor has been told."

**3. Chat: Hinglish red flag (0:55–1:10)**
Pick **#2 Rohan G. · Hinglish** → type `chakkar aa raha hai` → **Send**.
> *Say:* "Same rule set, both languages, no language detection. The reply comes back in Hinglish
> because that's his saved language."

**4. Chat: mixed sentence (1:10–1:25)**
Pick **#14 Varun J. · Hinglish** → type `side effect ho raha hai, feeling dizzy` → **Send**.
> *Say:* "Code-mixed sentences are the normal case in India. It's flagged on 'side effect ho raha'."

**5. Chat: a false alarm in the making, and STOP (1:25–1:50)**
Pick **#16 Deepak C. · Hinglish** → type `pehle chakkar aata tha, ab nahi aata` → **Send**.
Then pick **#9 Nikhil W. · EN** → type `STOP` → **Send** → tap **Send next check-in**.
> *Say:* "Deepak says the dizziness is gone, but the rules still flag it. That's a known bug we
> left visible. Nikhil sends STOP: he's opted out, and the next check-in is refused with a reason."

**6. Doctor screen: act on a red flag, and mark a false alarm (1:50–2:30)**
**Doctor** → open **Side effect / red flag · Kunal C.** → read it → tap **Called**.
Then open **Side effect / red flag · Deepak C.** → **False alarm** → **Messaged**.
> *Say:* "One screen: who, which plan day, what he said, why it was flagged, a suggested next step,
> and the last three messages. Ten seconds, one tap. Time to action is logged. Deepak's was a
> false alarm. The doctor still records how they reached him, and it lands in the Actioned list
> with a 'False alarm' chip."

**7. Kill the LLM: rules-only fallback (2:30–3:00)**
**Dashboard** → **Demo controls** → **Kill LLM** (amber banner: "LLM switched off (demo)").
**Chat** → pick **#21 Rajesh L. · EN** → type `chest pain since morning` → **Send**.
**Doctor** → the amber alert at the top; open **Rajesh L.**: it has a **rules-only** badge.
Back on **Dashboard** → **Restore LLM**.
> *Say:* "If the LLM is down, nothing stops. The rules keep flagging, the flag is marked rules-only
> so the doctor knows, and both screens show an alert."

**8. Fail sends: the banner and the retry (3:00–3:40)**
**Dashboard** → **Fail sends**. **Chat** → pick **#28 Ritesh E. · Hinglish** →
**Send next check-in** → "Send failed after 1 retry".
**Dashboard**: the banner says "1 check-in not sent". **Doctor**: the same alert at the top.
**Dashboard** → **Restore sends** → **Retry failed sends** in the banner → "Sent 1 of 1".
> *Say:* "A WhatsApp outage is visible within seconds. Each send is tried twice, the check-in stays
> scheduled, and one click resends it once the sender is back. Patient replies still reach the
> doctor the whole time."

**9. Close: the eval card again (3:40–4:00)**
**Dashboard**: Median time to action and False alarm share have moved; point at the eval card.
> *Say:* "This is rules plus an optional local LLM classifier, not RAG, and it never writes what
> the patient reads. What's not built, and the known bugs, are in NOT_BUILT.md."
