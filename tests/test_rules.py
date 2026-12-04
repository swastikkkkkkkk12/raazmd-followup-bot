"""Rule classifier cases: English, Hinglish, mixed or misspelled, and negations."""

import pytest

from app.bot import rules

EN = [
    ("feeling dizzy since yesterday", "red_flag", "feeling dizzy"),
    ("I have a headache every evening", "red_flag", "headache"),
    ("There's a rash on my arm", "red_flag", "rash"),
    ("my skin is itchy all day", "red_flag", "itchy"),
    ("chest pain when I climb stairs", "red_flag", "chest pain"),
    ("Feeling nauseous after taking it", "red_flag", "nauseous"),
    ("my stomach is upset", "red_flag", "stomach is upset"),
    ("lower back pain since Monday", "red_flag", "back pain"),
    ("I stopped the medicine last week", "stopped", "stopped the medicine"),
    ("I want to talk to a doctor", "asked_human", None),
    ("please call me back", "asked_human", "call me back"),
    ("I missed two doses this week", "missed", "missed"),
    ("forgot to take it on Sunday", "missed", "forgot to take"),
    ("All good, thanks", "ok", "all good"),
    ("Going well so far", "ok", "going well"),
]

HINGLISH = [
    ("chakkar aa raha hai", "red_flag", "chakkar aa raha"),
    ("pet kharab hai do din se", "red_flag", "pet kharab"),
    ("sar dard ho raha hai", "red_flag", None),
    ("khujli ho rahi hai", "red_flag", "khujli ho rahi"),
    ("ulti aa rahi hai", "red_flag", "ulti aa rahi"),
    ("seene mein dard hai", "red_flag", "seene mein dard"),
    ("bahut dard hai", "red_flag", "dard"),
    ("dawai band kar di", "stopped", None),
    ("maine dawai chhod di", "stopped", "dawai chhod di"),
    ("doctor se baat karni hai", "asked_human", "doctor se baat karni hai"),
    ("mujhe call karo", "asked_human", "mujhe call karo"),
    ("do din dawai nahi li", "missed", "dawai nahi li"),
    ("lena bhool gaya tha", "missed", None),
    ("sab theek hai", "ok", "sab theek hai"),
    ("sab badhiya hai ji", "ok", None),
]

MIXED_OR_MISSPELLED = [
    ("side effect ho raha hai, feeling dizzy", "red_flag", None),
    ("chakkr aa rha h", "red_flag", "chakkar aa raha"),
    ("chakar aa raha hai yaar", "red_flag", "chakkar aa raha"),
    ("pait kharaab hai", "red_flag", "pet kharab"),
    ("davai band kardi", "stopped", None),
    ("dawa band kar diya kyunki acha nahi lag raha tha", "stopped", None),
    ("feeling dizzzzy", "red_flag", "feeling dizzy"),
    ("hedache since morning", "red_flag", "headache"),
    ("stomachache after lunch", "red_flag", "stomach ache"),
    ("headache bahut ho raha hai", "red_flag", "headache"),
    ("chest pain ho raha hai", "red_flag", "chest pain"),
    ("rash aa gaya hai haath pe", "red_flag", "rash"),
    ("mujhe docter se baat karni hai", "asked_human", "doctor se baat karni hai"),
    ("dawa lena bhool gya", "missed", "lena bhool gaya"),
    ("goli chhod di", "stopped", "dawai chhod di"),
    ("tabiyat thik nahi hai", "red_flag", "tabiyat theek nahi"),
    ("sab badiya hai, no side effects", "ok", None),
    ("all good bhai, koi problem nahi", "ok", None),
]

NEGATIONS = [
    # (text, expected label): the symptom must NOT come out as a red flag
    ("no pain at all", "unclear"),
    ("not dizzy anymore", "unclear"),
    ("no headache today", "unclear"),
    ("dard nahi hai", "unclear"),
    ("chakkar nahi aa raha", "unclear"),
    ("khujli nahi hai, sab theek", "ok"),
    ("koi problem nahi", "ok"),
    ("no side effects", "ok"),
    ("koi side effect nahi", "ok"),
    ("No, all good", "ok"),
    ("I didn't stop the medicine", "unclear"),
    ("dawai band nahi ki", "unclear"),
    ("not good", "unclear"),
    # negation scoped to its own clause: the other symptom still counts
    ("no pain but feeling dizzy", "red_flag"),
    ("dard nahi par chakkar aa raha hai", "red_flag"),
    # phrases that contain a negation word are not cancelled
    ("theek nahi lag raha", "red_flag"),
    ("dard kam nahi ho raha", "red_flag"),
    ("not feeling well since yesterday", "red_flag"),
]


def _cases(rows, group):
    return [pytest.param(*row, id=f"{group}:{row[0]}") for row in rows]


@pytest.mark.parametrize("text,label,phrase",
                         _cases(EN, "en") + _cases(HINGLISH, "hinglish") + _cases(MIXED_OR_MISSPELLED, "mixed"))
def test_rule_cases(text, label, phrase):
    r = rules.classify(text)
    assert r["label"] == label, r
    assert r["phrase"], r
    if phrase:
        assert r["phrase"] == phrase, r


@pytest.mark.parametrize("text,label", _cases(NEGATIONS, "neg"))
def test_negations(text, label):
    assert rules.classify(text)["label"] == label


def test_case_counts():
    """About a third each of English, Hinglish, mixed/misspelled, plus negations."""
    assert len(EN) + len(HINGLISH) + len(MIXED_OR_MISSPELLED) + len(NEGATIONS) >= 30
    assert min(len(EN), len(HINGLISH), len(MIXED_OR_MISSPELLED)) >= 10
    assert len(NEGATIONS) >= 10


@pytest.mark.parametrize("raw,expected", [
    ("Chakkkkar aa rha h!!!", "chakar a raha hai"),
    ("DAVAI band kardi", "dawai band kar di"),
    ("pait kharaab", "pet kharab"),
    ("I don't know", "i dont know"),
    ("no pain, but dizzy", "no pain | dizy"),
])
def test_normalise(raw, expected):
    assert rules.normalise(raw) == expected


def test_short_words_need_exact_match():
    # "paint" is one letter from "pain"; "trash" from "rash"
    assert rules.classify("paint job at home today")["label"] == "unclear"
    assert rules.classify("took out the trash")["label"] == "unclear"


def test_every_phrase_matches_itself():
    loaded = rules.load_rules()
    for p in loaded.phrases:
        matched = rules.classify(p.text)["matches"]
        assert (p.label, p.text) in matched, (p.label, p.text, matched)


def test_both_languages_present_for_every_label():
    import yaml
    raw = yaml.safe_load(rules.RULES_PATH.read_text())
    for label in ("red_flag", "stopped", "asked_human", "ok", "missed"):
        assert raw["labels"][label]["en"] and raw["labels"][label]["hinglish"], label
    assert raw["negations"]["en"] and raw["negations"]["hinglish"]
