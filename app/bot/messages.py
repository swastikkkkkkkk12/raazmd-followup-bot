"""Every patient-facing message. Fixed templates only, English + Hinglish.

Rules: no medicine names (plans are "Plan A/B/C"), no medical, dosing or
diagnosis advice. The LLM never writes text the patient sees.
"""

LANGUAGES = ("en", "hinglish")

TEMPLATES = {
    "checkin_2": {
        "en": "Hi {name}, this is your RaazMD care team. It's day 2 of your {plan}. How is it going so far?",
        "hinglish": "Namaste {name}, RaazMD care team se message hai. Aapke {plan} ka aaj day 2 hai. Ab tak kaisa chal raha hai?",
    },
    "checkin_7": {
        "en": "Hi {name}, it's been one week on your {plan}. How is it going?",
        "hinglish": "Namaste {name}, aapke {plan} ko ek hafta ho gaya. Sab kaisa chal raha hai?",
    },
    "checkin_14": {
        "en": "Hi {name}, two weeks on your {plan} now. How are things going?",
        "hinglish": "Namaste {name}, aapke {plan} ko do hafte ho gaye. Sab kaisa chal raha hai?",
    },
    "checkin_refill": {
        "en": "Hi {name}, your {plan} is due for a refill in a few days. How has it been going?",
        "hinglish": "Namaste {name}, aapka {plan} kuch dinon mein refill hone wala hai. Ab tak kaisa raha?",
    },
    "ack_going_well": {
        "en": "Great to hear, thanks for letting us know. We'll check in again soon.",
        "hinglish": "Bahut accha, batane ke liye shukriya. Hum jaldi phir check karenge.",
    },
    "ack_missed": {
        "en": "Thanks for being honest, that's useful for your doctor to know. If you'd like to talk to your doctor, just reply here.",
        "hinglish": "Sach batane ke liye shukriya, yeh aapke doctor ke liye kaam ki baat hai. Doctor se baat karni ho toh yahin reply karein.",
    },
    "ack_free_text": {
        "en": "Thanks, noted.",
        "hinglish": "Shukriya, note kar liya.",
    },
    # Sent after "I am having a problem". The reply 1/2/3 is read by handler.py.
    "followup_problem": {
        "en": "Sorry to hear that. How is it right now? Reply 1 if it's mild, 2 if you're worried, 3 if you want to talk to your doctor.",
        "hinglish": "Yeh sunkar afsos hua. Abhi kaisa hai? Halka hai toh 1 bhejein, pareshani hai toh 2, doctor se baat karni hai toh 3.",
    },
    "followup_mild": {
        "en": "Thanks for telling us. We've noted it for your care team. If anything changes, just reply here.",
        "hinglish": "Batane ke liye shukriya. Humne aapki care team ke liye note kar liya hai. Kuch bhi badle toh yahin reply karein.",
    },
    # Sent whenever a flag is created (red flag, stopped, asked for a human).
    "doctor_told": {
        "en": "Thank you for telling us. Your doctor has been told and your care team will contact you soon. If it feels urgent, call 112 or go to the nearest hospital.",
        "hinglish": "Batane ke liye shukriya. Aapke doctor ko bata diya gaya hai, aapki care team jaldi aapse sampark karegi. Agar emergency lage toh 112 par call karein ya nazdeeki hospital jaayein.",
    },
    # Sent at most once per check-in when a reply can't be classified.
    "clarify": {
        "en": "Thanks. Could you tell us a little more? For example: is it going fine, did you miss some days, or are you having a problem?",
        "hinglish": "Shukriya. Thoda aur bata sakte hain? Jaise: sab theek chal raha hai, kuch din miss hue, ya koi problem ho rahi hai?",
    },
    "opt_out": {
        "en": "You're unsubscribed and won't get any more check-in messages from us. You can still contact your doctor any time.",
        "hinglish": "Aapko unsubscribe kar diya gaya hai, ab humse check-in messages nahi aayenge. Aap kabhi bhi apne doctor se sampark kar sakte hain.",
    },
}

# Quick-reply buttons shown under a check-in, in the patient's language.
QUICK_REPLIES = {
    "going_well": {"en": "Going well", "hinglish": "Sab theek chal raha hai"},
    "missed": {"en": "I missed a few days", "hinglish": "Kuch din miss ho gaye"},
    "problem": {"en": "I am having a problem", "hinglish": "Mujhe problem ho rahi hai"},
}


def render(key: str, language: str, **kwargs) -> str:
    lang = language if language in LANGUAGES else "en"
    return TEMPLATES[key][lang].format(**kwargs)


def quick_replies(language: str) -> list[dict]:
    lang = language if language in LANGUAGES else "en"
    return [{"id": k, "text": v[lang]} for k, v in QUICK_REPLIES.items()]


def template_key(body: str) -> str | None:
    """Which fixed template (either language) produced this body, if any.

    Only works for templates without placeholders, which is all the bot replies.
    """
    for key, versions in TEMPLATES.items():
        if body in versions.values():
            return key
    return None


def quick_reply_id(text: str) -> str | None:
    """Which button was tapped, matching either language's label."""
    t = text.strip().lower()
    for key, labels in QUICK_REPLIES.items():
        if t in (labels["en"].lower(), labels["hinglish"].lower()):
            return key
    return None
