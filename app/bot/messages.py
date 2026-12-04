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
    "ack_problem": {
        "en": "Sorry to hear that, thank you for telling us. We've noted it for your care team.",
        "hinglish": "Yeh sunkar afsos hua, batane ke liye shukriya. Humne aapki care team ke liye note kar liya hai.",
    },
    "ack_free_text": {
        "en": "Thanks, noted.",
        "hinglish": "Shukriya, note kar liya.",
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


def quick_reply_id(text: str) -> str | None:
    """Which button was tapped, matching either language's label."""
    t = text.strip().lower()
    for key, labels in QUICK_REPLIES.items():
        if t in (labels["en"].lower(), labels["hinglish"].lower()):
            return key
    return None
