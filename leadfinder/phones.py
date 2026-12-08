"""Phone parsing, validation and type hints. Never invents numbers: it only
normalizes digits that appeared in a source."""
import re
from dataclasses import dataclass
from typing import Optional

import phonenumbers
from phonenumbers import PhoneNumberType, number_type

PHONE_RE = re.compile(
    r"(?<![\d])(?:\+?1[\s.\-]?)?\(?([2-9]\d{2})\)?[\s.\-]?([2-9]\d{2})[\s.\-]?(\d{4})(?![\d])"
)

MOBILE_LABELS = re.compile(r"\b(cell|mobile|mob|text|c|m)\s*[:.)]", re.I)
OFFICE_LABELS = re.compile(r"\b(office|main|o|work|w|toll[- ]?free|switchboard|front desk)\s*[:.)]", re.I)
FAX_LABELS = re.compile(r"\b(fax|f)\s*[:.)]", re.I)

TYPES = ("mobile", "landline", "business", "unknown")
STATUSES = ("verified", "provider-supplied", "publicly-listed", "unverified")


@dataclass
class ParsedPhone:
    e164: str
    national10: str
    valid: bool
    toll_free: bool
    reason: str = ""


def parse(raw: str) -> Optional[ParsedPhone]:
    """Return ParsedPhone, or None if no plausible 10-digit US/Canada number."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    # strip extensions
    s = re.split(r"(?i)\s*(?:ext\.?|x|#)\s*\d+\s*$", s)[0]
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return ParsedPhone("", digits, False, False, f"wrong length ({len(digits)} digits)")
    try:
        num = phonenumbers.parse("+1" + digits, None)
    except phonenumbers.NumberParseException as e:
        return ParsedPhone("", digits, False, False, f"unparseable: {e}")
    e164 = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
    if not phonenumbers.is_valid_number(num):
        return ParsedPhone(e164, digits, False, False, "invalid area code/exchange")
    if re.fullmatch(r"(\d)\1{9}", digits) or digits[3:6] == "555" and digits[6:8] == "01":
        return ParsedPhone(e164, digits, False, False, "fictional/placeholder number")
    t = number_type(num)
    return ParsedPhone(e164, digits, True, t == PhoneNumberType.TOLL_FREE)


def format_for_export(e164: str, style: str) -> str:
    d = re.sub(r"\D", "", e164)[-10:]
    if style == "e164":
        return "+1" + d
    if style == "pretty":
        return f"({d[:3]}) {d[3:6]}-{d[6:]}"
    return d


def find_phones(text: str):
    """Yield (raw_match, start, end) for phone-like strings in free text."""
    for m in PHONE_RE.finditer(text or ""):
        yield m.group(0), m.start(), m.end()


def label_type(context: str) -> str:
    """Classify from a source label right before the number. Only an explicit
    label counts; otherwise 'unknown'. 'fax' -> 'fax' (caller drops it)."""
    ctx = (context or "")[-25:]
    if FAX_LABELS.search(ctx):
        return "fax"
    if MOBILE_LABELS.search(ctx):
        return "mobile"
    if OFFICE_LABELS.search(ctx):
        return "business"
    return "unknown"
