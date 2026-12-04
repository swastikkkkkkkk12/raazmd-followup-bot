"""Hard rule 3: no medicine names in patient messages, seed data or the UI."""

import re
from pathlib import Path

from sqlmodel import select

from app.models import Message, Prescription

ROOT = Path(__file__).resolve().parent.parent

BLOCKLIST = [
    # ED / PE / hair-loss / testosterone, common in men's health
    "sildenafil", "tadalafil", "vardenafil", "avanafil", "udenafil", "dapoxetine",
    "viagra", "cialis", "levitra", "stendra", "kamagra", "manforce", "suhagra", "penegra",
    "tadacip", "megalis", "vidalista", "priligy", "duratia",
    "finasteride", "dutasteride", "minoxidil", "propecia", "avodart", "rogaine",
    "testosterone", "clomiphene", "anastrozole", "tamsulosin",
    # common generics that should never appear either
    "paracetamol", "acetaminophen", "ibuprofen", "aspirin", "metformin", "atorvastatin",
    "amlodipine", "omeprazole", "pantoprazole", "azithromycin", "amoxicillin",
    "cetirizine", "dolo", "crocin", "combiflam",
]
PATTERN = re.compile(r"\b(" + "|".join(BLOCKLIST) + r")\b", re.IGNORECASE)

SCANNED = [ROOT / "app/bot/messages.py", ROOT / "app/seed.py",
           *sorted((ROOT / "app/templates").glob("*.html")), *sorted((ROOT / "app/static").glob("*.js")),
           *[ROOT / f for f in ("README.md", "ARCHITECTURE.md", "NOT_BUILT.md", "DEMO_SCRIPT.md")]]


def test_source_files_have_no_medicine_names():
    hits = []
    for path in SCANNED:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if m := PATTERN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{n}: {m.group(0)}")
    assert not hits, "medicine names found:\n" + "\n".join(hits)


def test_seeded_database_has_no_medicine_names(seeded):
    texts = [m.body for m in seeded.exec(select(Message))]
    texts += [rx.plan_name for rx in seeded.exec(select(Prescription))]
    assert texts
    assert not [t for t in texts if PATTERN.search(t)]


def test_blocklist_catches_a_name():
    assert PATTERN.search("Take your Tadalafil daily")
