"""Person-name parsing and matching keys."""
import re
import unicodedata

SUFFIXES = {"JR", "SR", "II", "III", "IV", "V", "PA", "P.A.", "ESQ", "CPA", "MD", "DDS", "PHD", "LLC", "INC"}
PARTICLES = {"de", "del", "della", "la", "las", "los", "van", "von", "der", "da", "dos", "das", "di", "du", "le", "st", "st.", "mac", "bin", "al"}
PREFIXES = {"MR", "MRS", "MS", "DR", "MISS"}
BUSINESS_WORDS = re.compile(
    r"\b(LLC|INC|CORP|CORPORATION|COMPANY|CO\.?|GROUP|REALTY|REAL ESTATE|PROPERTIES|ASSOCIATES|"
    r"PARTNERS|HOLDINGS|TEAM|ENTERPRISES|LP|LLP|PLLC|PA|TRUST|SERVICES|MANAGEMENT|INVESTMENTS)\b",
    re.I,
)
NOT_NAME = set("""
our us we you your the and of for to in at by with more view read send call now email phone office team about home
contact agents agent sales associate associates broker brokers realtor realtors real estate property properties homes
listing listings search meet profile message cell mobile fax website licensed license florida miami orlando tampa
new click here learn join careers buy sell rent luxury group company welcome page menu login sign map directions
services service management director manager president ceo owner founder partner principal assistant coordinator
specialist consultant advisor insurance health life private schedule book appointment free quote reviews testimonials
""".split())
NAME_TOKEN = re.compile(r"^[A-Za-z][A-Za-z'\-\.]*$")


def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()


def looks_like_business(s: str) -> bool:
    return bool(BUSINESS_WORDS.search(s or ""))


def split_name(raw: str):
    """Return (first, middle, last) or None if this isn't a person name.
    Handles 'LAST, FIRST MIDDLE' (DBPR style) and 'First M. Last'."""
    s = _clean(raw)
    if not s or looks_like_business(s) or any(ch.isdigit() for ch in s):
        return None
    if "," in s:
        last, rest = s.split(",", 1)
        rest_toks = [t for t in rest.replace(",", " ").split() if t.upper().strip(".") not in SUFFIXES]
        last_toks = [t for t in last.split() if t.upper().strip(".") not in SUFFIXES]
        if not rest_toks or not last_toks:
            return None
        first, middle, last = rest_toks[0], " ".join(rest_toks[1:]), " ".join(last_toks)
    else:
        toks = [t for t in s.split() if t.upper().strip(".") not in SUFFIXES | PREFIXES]
        if len(toks) < 2 or len(toks) > 4:
            return None
        mid, lastt = toks[1:-1], [toks[-1]]
        while mid and mid[-1].lower() in PARTICLES:
            lastt.insert(0, mid.pop())
        first, middle, last = toks[0], " ".join(mid), " ".join(lastt)
    for t in (first + " " + last).split():
        if not NAME_TOKEN.match(t):
            return None
    if {t.lower().strip(".") for t in (first + " " + last).split()} & NOT_NAME:
        return None
    if len(first.strip(".")) < 2 or len(last.strip(".")) < 2:
        return None
    return _title(first), _title(middle), _title(last)


def _title(s: str) -> str:
    def cap(w):
        if not w:
            return w
        parts = re.split(r"([\-'])", w.lower())
        out = "".join(p.capitalize() if p not in "-'" else p for p in parts)
        if out.startswith("Mc") and len(out) > 2:
            out = "Mc" + out[2].upper() + out[3:]
        return out
    return " ".join(cap(w) for w in s.split())


def person_key(first: str, last: str) -> str:
    f = re.sub(r"[^a-z]", "", _clean(first).lower())
    l = re.sub(r"[^a-z]", "", _clean(last).lower())
    return f"{f}|{l}"


def is_plausible_person_text(s: str) -> bool:
    s = _clean(s)
    if not s or len(s) > 60:
        return False
    return split_name(s) is not None
