"""Normalisation helpers. A facility's identity is its physical address, so the
address normaliser is the most important function in the project."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

DIRECTIONS = {
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
}
SUFFIXES = {
    "street": "st", "st": "st", "avenue": "ave", "ave": "ave", "av": "ave",
    "road": "rd", "rd": "rd", "drive": "dr", "dr": "dr", "lane": "ln", "ln": "ln",
    "boulevard": "blvd", "blvd": "blvd", "pike": "pike", "pk": "pike", "pke": "pike",
    "court": "ct", "ct": "ct", "place": "pl", "pl": "pl", "parkway": "pkwy",
    "pkwy": "pkwy", "highway": "hwy", "hwy": "hwy", "circle": "cir", "cir": "cir",
    "way": "way", "terrace": "ter", "square": "sq",
}
UNIT_RE = re.compile(r"\b(suite|ste|unit|apt|#)\s*\w+$")

STATE_ABBR = {
    "ohio": "OH", "michigan": "MI", "indiana": "IN", "pennsylvania": "PA",
    "colorado": "CO", "illinois": "IL", "kentucky": "KY", "west virginia": "WV",
}

# Website care offerings -> CRM care_type picklist
CARE_MAP = {
    "assisted living": "Assisted Living",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "independent living": "Independent Living",
}

NAME_NOISE = {
    "bellhaven", "the", "of", "at", "and", "senior", "living", "community",
    "communities", "llc", "inc",
}
NAME_SYNONYMS = {
    "rehab": "rehabilitation", "centre": "center", "healthcare": "health care",
    "&": "and",
}


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def norm_state(s: str) -> str:
    s = clean(s)
    return STATE_ABBR.get(s.lower(), s.upper())


def norm_zip(z: str) -> str:
    m = re.match(r"\s*(\d{5})", z or "")
    return m.group(1) if m else ""


def is_po_box(street: str) -> bool:
    return bool(re.match(r"\s*p\.?\s*o\.?\s*box\b", street or "", re.I))


def norm_street(street: str) -> tuple[str, str]:
    """Return (house_number, normalised street name) — e.g.
    '4850 Northwest Sylvania Avenue' -> ('4850', 'nw sylvania ave')
    '199 Barks Road West'             -> ('199', 'barks rd w')"""
    s = clean(street).lower().replace(".", "").replace(",", "")
    s = UNIT_RE.sub("", s).strip()
    m = re.match(r"^(\d+[a-z]?)\s+(.*)$", s)
    if not m:
        return "", s
    num, rest = m.groups()
    toks = []
    for t in rest.split():
        t = DIRECTIONS.get(t, t)
        t = SUFFIXES.get(t, t)
        toks.append(t)
    return num, " ".join(toks)


def zip_close(a: str, b: str) -> bool:
    """Equal, or one adjacent transposition / one wrong digit (data-entry typo)."""
    if not a or not b or len(a) != len(b):
        return False
    if a == b:
        return True
    diffs = [i for i in range(len(a)) if a[i] != b[i]]
    if len(diffs) == 1:
        return True
    if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
        i = diffs[0]
        return a[i] == b[i + 1] and a[i + 1] == b[i]
    return False


def name_tokens(name: str) -> list[str]:
    s = clean(name).lower().replace("-", " ").replace("&", " & ")
    toks = []
    for t in s.split():
        toks.extend(NAME_SYNONYMS.get(t, t).split())   # whole-token synonyms only
    toks = [re.sub(r"[^a-z0-9]", "", t) for t in toks]
    return [t for t in toks if t and t not in NAME_NOISE]


def name_similarity(a: str, b: str) -> float:
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return 0.0
    seq = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    jac = len(set(ta) & set(tb)) / len(set(ta) | set(tb))
    return round(max(seq, jac), 3)


def names_equivalent(a: str, b: str) -> bool:
    """Exact same display name, ignoring case and whitespace only."""
    return clean(a).lower() == clean(b).lower()


def street_similarity(a: str, b: str) -> float:
    return round(SequenceMatcher(None, a, b).ratio(), 3)


def care_types(offerings: list[str]) -> list[str]:
    out = []
    for o in offerings:
        ct = CARE_MAP.get(clean(o).lower())
        if ct and ct not in out:
            out.append(ct)
    return out


def norm_phone(p: str) -> str:
    return re.sub(r"\D", "", p or "")[-10:]
