"""Parsing helpers for money, dates and descriptions. Pure functions, no I/O."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_CURRENCY_CHARS = re.compile(r"[\s$€£¥₹]|USD|EUR|GBP|CAD|AUD", re.I)
_EU_NUMBER = re.compile(r"^-?\d{1,3}(\.\d{3})*,\d{1,2}$|^-?\d+,\d{2}$")


def parse_amount(value):
    """Turn '$1,234.56', '(12.00)', '12.00-', '45.10 CR', -3.5 ... into signed cents.

    Returns None when the value is not a number.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding="ROUND_HALF_UP"))
    s = str(value).strip()
    if not s:
        return None
    sign = 1
    upper = s.upper()
    if upper.endswith("CR"):
        s = s[:-2]
    elif upper.endswith("DR"):
        s, sign = s[:-2], -1
    s = _CURRENCY_CHARS.sub("", s)
    if s.startswith("(") and s.endswith(")"):
        s, sign = s[1:-1], -sign
    if s.endswith("-"):
        s, sign = s[:-1], -sign
    if s.startswith("+"):
        s = s[1:]
    if s.startswith("-"):
        s, sign = s[1:], -sign
    if _EU_NUMBER.match(s):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        return None
    try:
        cents = (Decimal(s) * 100).quantize(Decimal("1"), rounding="ROUND_HALF_UP")
    except InvalidOperation:
        return None
    return sign * int(cents)


DATE_FORMATS = [
    "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%d/%m/%y",
    "%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y", "%d.%m.%y", "%b %d, %Y", "%b %d %Y", "%d %b %Y",
    "%B %d, %Y", "%B %d %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%Y%m%d",
]


def _clean_date_text(s):
    s = str(s).strip()
    s = re.sub(r"\s+", " ", s)
    s = s.replace("Sept ", "Sep ")
    # drop a time part such as "2026-01-05 00:00:00" or "01/05/2026 13:45"
    s = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", s)
    return s.rstrip(".")


def parse_date(value, fmt=None):
    """Parse one value into a date, optionally forcing a format."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = _clean_date_text(value)
    formats = [fmt] if fmt else DATE_FORMATS
    for f in formats:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def best_date_format(values):
    """Pick the single format that parses the most values in a column.

    Banks are consistent within one file, so choosing one format per column
    resolves day/month ambiguity (03/04 = March 4 in US files, 3 April in UK files).
    Ties go to the earlier format in DATE_FORMATS (ISO, then US).
    """
    texts = [v for v in values if v not in (None, "") and not isinstance(v, (date, datetime))]
    if not texts:
        return None
    best, best_count = None, 0
    for f in DATE_FORMATS:
        count = sum(1 for v in texts if parse_date(v, f))
        if count > best_count:
            best, best_count = f, count
    return best


_NOISE = re.compile(r"[#*]|\b\d{4,}\b|\b(pos|debit|purchase|card|visa|mc|ach|ppd|web|id)\b", re.I)


def normalize_description(desc):
    """Lower-case, drop reference numbers and punctuation so the same merchant compares equal."""
    s = (desc or "").lower()
    s = _NOISE.sub(" ", s)
    s = re.sub(r"[^a-z0-9&+ ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def merchant_key(desc):
    """First three meaningful words, used to group recurring payments."""
    words = normalize_description(desc).split()
    return " ".join(words[:3])


def month_of(iso_date):
    return iso_date[:7]


def shift_month(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7])
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def month_range(start, end):
    out, cur = [], start
    while cur <= end:
        out.append(cur)
        cur = shift_month(cur, 1)
    return out
