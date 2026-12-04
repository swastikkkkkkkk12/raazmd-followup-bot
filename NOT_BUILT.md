# Not built / known limits

## Rules miss negations that are far from the symptom

The rules cancel a symptom only when a negation word is close to it (English cues up to 3 words
before, "nahi" up to 2 words after). Replies that say a symptom is *gone* are still flagged:

- "pehle chakkar aata tha, ab nahi aata" → red_flag on "chakkar" ("nahi" is too far away)
- "I stopped feeling dizzy yesterday, much better now" → red_flag on "feeling dizzy"

The doctor marks these as false alarms. Both are in the seed data, so they show on the doctor
screen and in the dashboard's false alarm share. The rules are left as they are on purpose: tuning
them here would change the eval numbers. A fix (e.g. past-tense / "ab nahi" patterns, or sending
such replies to the LLM) should be measured on the eval set first.
