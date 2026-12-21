"""Deterministic matching of user wording to the labels and options that are actually on screen."""

from __future__ import annotations

import re
from datetime import date, datetime

from dateutil import parser as date_parser

from app.contracts import FieldDescriptor, OptionDesc

_LABEL_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "and", "or", "is", "are", "with", "by", "at"}
_VALUE_STOP = {"the", "an", "of", "for", "to", "in", "on", "and", "or", "is", "are", "with", "by", "at"}
# Words that appear in many labels and do not identify a field by themselves.
_GENERIC = {
    "project",
    "tender",
    "name",
    "details",
    "detail",
    "field",
    "number",
    "no",
    "id",
    "code",
    "type",
    "value",
    "info",
    "information",
    "select",
    "enter",
    "choose",
}


def norm(text: str) -> str:
    text = text.lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%.]+", " ", text)).strip(" .")


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def tokens(text: str, stop: set[str] = _LABEL_STOP) -> set[str]:
    return {_stem(w) for w in norm(text).split() if w not in stop}


def distinctive(text: str) -> set[str]:
    return tokens(text) - _GENERIC


def strip_parenthetical(label: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", label).strip()


def label_score(target: str, label: str) -> float:
    a, b = norm(target), norm(label)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a == norm(strip_parenthetical(label)):
        return 0.97
    ta, tb = tokens(target), tokens(label)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 0.95
    if ta <= tb:
        return 0.6 + 0.3 * len(ta) / len(tb)
    if tb <= ta:
        return 0.6 + 0.25 * len(tb) / len(ta)
    return 0.8 * len(ta & tb) / len(ta | tb)


def grounded(user_words: str, label: str) -> bool:
    """True when the user's own words name this field (not just a related one, e.g. "title" vs "description")."""
    wanted = distinctive(label) or tokens(label)
    return bool(wanted & tokens(user_words))


def match_options(value: str, options: list[OptionDesc]) -> list[OptionDesc]:
    v = norm(value)
    live = [o for o in options if not o.disabled]
    if not v:
        return []
    exact = [o for o in live if norm(o.label) == v or norm(o.id) == v]
    if exact:
        return exact
    prefix = [o for o in live if norm(o.label).startswith(v) or v.startswith(norm(o.label) + " ")]
    if prefix:
        return prefix
    vt = tokens(value, _VALUE_STOP)
    inside = [o for o in live if vt and vt <= tokens(o.label, _VALUE_STOP)]
    if inside:
        return inside
    return [o for o in live if tokens(o.label, _VALUE_STOP) and tokens(o.label, _VALUE_STOP) <= vt]


_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def parse_number(value: str) -> str | None:
    match = _NUMBER.search(value.replace(" ", " "))
    if not match:
        return None
    text = match.group().replace(",", "")
    return text.rstrip("0").rstrip(".") if "." in text else text


_UNIT_WORDS = {
    "%": "percent",
    "percent": "percent",
    "pct": "percent",
    "hour": "hours",
    "hours": "hours",
    "hrs": "hours",
    "day": "days",
    "days": "days",
    "week": "weeks",
    "weeks": "weeks",
    "wk": "weeks",
    "wks": "weeks",
    "month": "months",
    "months": "months",
    "mo": "months",
    "year": "years",
    "years": "years",
    "yr": "years",
    "yrs": "years",
}
_VALUE_UNIT = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(%|[A-Za-z]+)")
_LABEL_UNIT = re.compile(r"\(\s*(%|[A-Za-z]+)\s*\)")


def unit_conflict(value: str, label: str) -> tuple[str, str] | None:
    """(value unit, field unit) when the person's number is in a different unit than the field's label states,
    e.g. "15 years" for "Warranty (months)". Never converted: the person is asked for the value in the field's unit."""
    found = _VALUE_UNIT.search(value)
    wanted = _LABEL_UNIT.search(label)
    if not found or not wanted:
        return None
    given = _UNIT_WORDS.get(found.group(1).lower())
    expected = _UNIT_WORDS.get(wanted.group(1).lower())
    return (given, expected) if given and expected and given != expected else None


def within(number: str, field: FieldDescriptor) -> str | None:
    """Problem text if the number breaks the control's own min/max, else None."""
    c = field.constraints
    try:
        n = float(number)
        if c and c.min is not None and n < float(c.min):
            return f"must be at least {c.min}"
        if c and c.max is not None and n > float(c.max):
            return f"must be at most {c.max}"
    except ValueError:
        return "is not a number"
    return None


_NUMERIC_DATE = re.compile(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\s*$")


def parse_dates(value: str, today: date) -> list[date]:
    text = value.strip()
    try:
        return [date.fromisoformat(text)]
    except ValueError:
        pass
    m = _NUMERIC_DATE.match(text)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        readings = set()
        for day, month in ((a, b), (b, a)):
            try:
                readings.add(date(y, month, day))
            except ValueError:
                pass
        return sorted(readings)
    try:
        parsed = date_parser.parse(text, default=datetime(today.year, today.month, today.day), dayfirst=True)
    except (ValueError, OverflowError):
        return []
    return [parsed.date()]


_NUMERIC_DATE_IN_TEXT = re.compile(r"(?<![\d/.\-])(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})(?![\d/\-]|\.\d)")


def restore_ambiguity(readings: list[date], words: str, today: date) -> list[date]:
    """A model may normalise "05/02/2027" to one ISO date and lose the ambiguity. If the person's own words hold a
    numeric date with two readings and the model picked one of them, both readings come back so the person is asked."""
    if len(readings) != 1:
        return readings
    for match in _NUMERIC_DATE_IN_TEXT.finditer(words):
        alternatives = parse_dates(match.group(0), today)
        if len(alternatives) > 1 and readings[0] in alternatives:
            return alternatives
    return readings


_NEGATIONS = {"no", "not", "without", "none", "never", "nil", "isn", "don", "doesn", "won"}
_RELATIVE = {"today", "tomorrow", "next", "this", "coming", "week", "month", "day", "year", "end", "within", "after"}
_FILLER = {"a", "an", "the", "of", "for", "to", "in", "on", "and", "or", "is", "are", "with", "by", "at", "it", "s"}
_NUMBER_IN_TEXT = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _words(text: str) -> set[str]:
    found = {_stem(w) for w in re.findall(r"[a-z]+", text.lower()) if w not in _FILLER}
    if "%" in text:
        found |= {"percent", "percentage"}
    return found


def _numbers(text: str) -> set[float]:
    out: set[float] = set()
    for match in _NUMBER_IN_TEXT.finditer(text):
        try:
            out.add(float(match.group().replace(",", "")))
        except ValueError:
            continue
    return out


def _carried(candidate: str, words: set[str], numbers: set[float]) -> bool:
    """Every number in the candidate is in the message, and (if it has words) at least one of its words is."""
    if not _numbers(candidate) <= numbers:
        return False
    own = _words(candidate)
    return not own or bool(own & words)


def stated(value: str, message: str, kind: str, label: str = "", option_label: str = "") -> bool:
    """True when the person's own message carries this value. Small models invent plausible values for fields
    nobody mentioned (a "No" for a joint venture, a "Compliant" from a product name, a default currency): those
    never reach the form. Deliberately lenient in the other direction: one shared word or the number suffices."""
    if not message.strip():
        return True
    words, numbers = _words(message), _numbers(message)
    flag = parse_bool(value)
    if flag is not None and kind in ("radio", "checkbox", "select"):
        named = bool((distinctive(label) or tokens(label)) & words) or bool(_words(label) & words)
        return named and (flag or bool(_NEGATIONS & words))
    if kind == "date":
        if _RELATIVE & words:
            return True
        today = date.today()
        readings = parse_dates(value, today)
        return any(float(d.day) in numbers for d in readings) or _carried(value, words, numbers)
    return _carried(value, words, numbers) or bool(option_label and _carried(option_label, words, numbers))


def parse_bool(value: str) -> bool | None:
    v = norm(value)
    if v in {"yes", "y", "true", "on", "checked", "required", "1"}:
        return True
    if v in {"no", "n", "false", "off", "unchecked", "not required", "none", "0"}:
        return False
    return None


def is_empty(value: object) -> bool:
    return value is None or value == "" or value == []


def same_value(field: FieldDescriptor, new: str | bool | list[str]) -> bool:
    current = field.value
    if isinstance(new, list) or isinstance(current, list):
        return sorted(new if isinstance(new, list) else []) == sorted(current if isinstance(current, list) else [])
    if isinstance(new, bool) or isinstance(current, bool):
        return current == new
    if field.kind == "number":
        try:
            return float(str(current)) == float(str(new))
        except ValueError:
            return False
    return norm(str(current or "")) == norm(str(new))


def human(field: FieldDescriptor) -> str:
    """How to refer to a field in a message: label, plus grid row when needed."""
    if field.row:
        return f"{field.label} ({field.row.grid} row {field.row.index})"
    return field.label
