"""Rule classifier: normalise the reply, fuzzy-match the phrases in rules.yaml.

English and Hinglish phrases are checked on every message; there is no language
detection. Returns a label plus the phrase that decided it.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from rapidfuzz import fuzz

RULES_PATH = Path(__file__).with_name("rules.yaml")

# Canonical spelling <- common variants. Applied per word, after repeated letters
# are collapsed (both sides go through the same collapse, so "chakkar" == "chakar").
SPELLINGS = {
    "chakkar": ["chakkr", "chakker", "chkkar", "chakkur"],
    "dawai": ["dawa", "davai", "dava", "dwai", "dwa", "dvai", "dawaai", "davaai", "dawayi", "davayi",
              "goli", "goliyan", "goliya"],
    "medicine": ["medicin", "medecine", "medicines", "meds", "medication", "medications",
                 "tablet", "tablets", "pill", "pills"],
    "pet": ["pait", "peit"],
    "kharab": ["khrab", "kharaab", "khraab", "kharb", "karab"],
    "nahi": ["nahin", "nhi", "nai", "nahee", "nahii", "nhin", "nahiin"],
    "raha": ["rha"],
    "rahi": ["rhi"],
    "rahe": ["rhe"],
    "hai": ["h", "hain", "hy", "haii"],
    "kar": ["kr"],
    "kar di": ["kardi", "krdi"],
    "kar diya": ["kardiya", "krdiya"],
    "ho raha": ["horaha", "hora"],
    "theek": ["thik", "thek", "tik", "teek", "thk"],
    "accha": ["acha", "achha", "achcha", "acchha"],
    "badhiya": ["badiya", "badhia", "badia", "bdiya"],
    "dard": ["drd", "darad"],
    "khujli": ["khujali", "khujlee", "kujli"],
    "ulti": ["ulty", "ultee"],
    "sar": ["sir"],
    "sar dard": ["sardard", "sirdard"],
    "pet dard": ["petdard", "paitdard"],
    "doctor": ["dr", "doc", "docter", "doctr", "daktar", "doctar", "dactor"],
    "bhool": ["bhul", "bhol"],
    "gaya": ["gya"],
    "gayi": ["gyi", "gai"],
    "gaye": ["gye"],
    "mujhe": ["mjhe", "muje", "mujhey"],
    "band": ["bandh", "bnd"],
    "chhod": ["chhor"],
    "kuch": ["kch"],
    "tabiyat": ["tabiyet", "tabeeyat", "tabyat", "tabeyat"],
    "saans": ["sans"],
    "dizzy": ["dizzi"],
}

# Clause boundaries: punctuation (handled in _clauses) and these words.
CONJUNCTIONS = {"but", "lekin", "magar", "par", "pr", "however", "though", "although"}


def _collapse(word: str) -> str:
    return re.sub(r"([a-z])\1+", r"\1", word)


def _build_spelling_map() -> dict[str, list[str]]:
    out = {}
    for canonical, variants in SPELLINGS.items():
        target = [_collapse(w) for w in canonical.split()]
        for v in variants + [canonical]:
            key = _collapse(v)
            if key != " ".join(target):
                out[key] = target
    return out


_SPELLING = _build_spelling_map()


def _words(text: str) -> list[str]:
    """Lowercase, drop punctuation, collapse repeats, map spellings."""
    text = re.sub(r"['’`]", "", text.lower())  # don't -> dont
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    out = []
    for w in text.split():
        w = _collapse(w)
        out.extend(_SPELLING.get(w, [w]))
    return out


def _clauses(text: str) -> list[list[str]]:
    clauses = []
    for part in re.split(r"[.,!?;:\n|/]+", text):
        cur = []
        for w in _words(part):
            if w in CONJUNCTIONS:
                if cur:
                    clauses.append(cur)
                cur = []
            else:
                cur.append(w)
        if cur:
            clauses.append(cur)
    return clauses


def normalise(text: str) -> str:
    """Normalised text, clauses separated by ' | ' (for debugging and tests)."""
    return " | ".join(" ".join(c) for c in _clauses(text))


@dataclass(frozen=True)
class Phrase:
    label: str
    text: str  # as written in rules.yaml
    words: tuple[str, ...]
    exempt: bool  # already contains a negation word, so never cancelled


@dataclass(frozen=True)
class Rules:
    threshold: float
    priority: tuple[str, ...]
    phrases: tuple[Phrase, ...]
    negations: tuple[Phrase, ...]
    cues_before: frozenset[str]
    cues_after: frozenset[str]

    @property
    def cues(self) -> frozenset[str]:
        return self.cues_before | self.cues_after


@lru_cache(maxsize=1)
def load_rules(path: Path = RULES_PATH) -> Rules:
    raw = yaml.safe_load(path.read_text())
    cues_before = frozenset(_collapse(c) for c in raw["negation_cues"]["en_before"])
    cues_after = frozenset(w for c in raw["negation_cues"]["hinglish_after"] for w in _words(c))
    cues = cues_before | cues_after

    def make(label: str, text: str) -> Phrase:
        words = tuple(_words(text))
        return Phrase(label, text, words, exempt=bool(cues & set(words)))

    phrases = tuple(
        make(label, text)
        for label, langs in raw["labels"].items()
        for lang in ("en", "hinglish")
        for text in langs[lang]
    )
    negations = tuple(make("negation", t) for lang in ("en", "hinglish") for t in raw["negations"][lang])
    return Rules(float(raw["threshold"]), tuple(raw["priority"]), phrases, negations,
                 cues_before, cues_after)


def _spans(phrase: Phrase, clause: list[str], rules: Rules) -> list[tuple[int, int]]:
    """Token spans in the clause where the phrase matches.

    Guards that keep fuzzy matching from inventing words:
    - phrases of 4 letters or fewer ("dard", "pain", "ok") match exactly;
    - every word of a fuzzy match starts with the same letter ("hedache" ok, "sahi" != "nahi");
    - a phrase that contains a negation word only matches where that word really is.
    """
    k = len(phrase.words)
    target, target_joined = " ".join(phrase.words), "".join(phrase.words)
    exact_only = len(target_joined) <= 4
    must_have = set(phrase.words) & rules.cues
    found = []
    for w in (k, k - 1) if k > 1 and not must_have else (k,):
        for i in range(len(clause) - w + 1):
            window = clause[i:i + w]
            if not must_have <= set(window):
                continue
            if exact_only:
                hit = w == k and tuple(window) == phrase.words
            elif w == k:
                hit = (all(a[0] == b[0] for a, b in zip(window, phrase.words))
                       and fuzz.ratio(" ".join(window), target) >= rules.threshold)
            else:  # one word fewer: "stomachache" vs "stomach ache"
                hit = (window[0][0] == target_joined[0]
                       and fuzz.ratio("".join(window), target_joined) >= rules.threshold)
            if hit:
                found.append((i, i + w))
    return found


def _negated(span: tuple[int, int], clause: list[str], neg_spans: list[tuple[int, int]], rules: Rules) -> bool:
    s, e = span
    if any(ns < e and s < ne for ns, ne in neg_spans):
        return True
    if rules.cues_before & set(clause[max(0, s - 3):s]):
        return True
    return bool(rules.cues_after & set(clause[e:e + 2]))


def classify(text: str, rules: Rules | None = None) -> dict:
    """{"label": red_flag|stopped|asked_human|missed|ok|unclear, "phrase": str|None,
    "matches": [(label, phrase)], "negated": [phrase]}"""
    rules = rules or load_rules()
    matches, negated = [], []
    for clause in _clauses(text):
        neg_spans = [sp for n in rules.negations for sp in _spans(n, clause, rules)]
        for p in rules.phrases:
            for span in _spans(p, clause, rules):
                if not p.exempt and _negated(span, clause, neg_spans, rules):
                    negated.append(p.text)
                else:
                    matches.append(p)
                    break

    for label in rules.priority:
        hits = [p for p in matches if p.label == label]
        if hits:
            best = max(hits, key=lambda p: (len(p.words), len("".join(p.words))))
            return {"label": label, "phrase": best.text,
                    "matches": [(p.label, p.text) for p in matches], "negated": negated}
    return {"label": "unclear", "phrase": None, "matches": [], "negated": negated}
