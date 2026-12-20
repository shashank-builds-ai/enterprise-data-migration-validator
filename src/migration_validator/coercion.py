"""Type-coercion rules for messy source values.

Real customer exports arrive as strings with thousands separators, currency
symbols, ``Y/N`` flags and three different date formats in one column.  Each
rule either produces a clean target value or fails loudly -- never guesses.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from .models import FieldSpec

_TRUE = {"true", "t", "yes", "y", "1", "on"}
_FALSE = {"false", "f", "no", "n", "0", "off"}
_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%Y/%m/%d", "%m-%d-%Y")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MISSING_STRINGS = {"", "null", "none", "n/a", "na", "-", "unknown"}


class CoercionError(ValueError):
    pass


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip().lower() in _MISSING_STRINGS


def coerce_value(value: Any, spec: FieldSpec) -> Any:
    """Coerce ``value`` to ``spec.type`` or raise :class:`CoercionError`."""
    kind = spec.type
    if kind == "string":
        if isinstance(value, (dict, list)):
            raise CoercionError(f"expected scalar, got {type(value).__name__}")
        return str(value).strip()
    if kind == "int":
        if isinstance(value, bool):
            raise CoercionError("boolean is not an int")
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            if value.is_integer():
                return int(value)
            raise CoercionError(f"{value!r} is not a whole number")
        text = str(value).strip().replace(",", "").replace("$", "")
        try:
            return int(text)
        except ValueError:
            try:
                as_float = float(text)
            except ValueError:
                raise CoercionError(f"{value!r} is not an integer") from None
            if as_float.is_integer():
                return int(as_float)
            raise CoercionError(f"{value!r} is not a whole number") from None
    if kind == "float":
        if isinstance(value, bool):
            raise CoercionError("boolean is not a float")
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip().replace(",", "").replace("$", "").rstrip("%")
        try:
            return float(text)
        except ValueError:
            raise CoercionError(f"{value!r} is not a number") from None
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise CoercionError(f"{value!r} is not a boolean")
    if kind == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        text = str(value).strip()
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                continue
        raise CoercionError(f"{value!r} is not a recognised date")
    if kind == "email":
        text = str(value).strip().lower()
        if not _EMAIL_RE.match(text):
            raise CoercionError(f"{value!r} is not a valid email")
        return text
    if kind == "phone":
        digits = re.sub(r"\D", "", str(value))
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        if len(digits) != 10:
            raise CoercionError(f"{value!r} is not a 10-digit phone number")
        return digits
    raise CoercionError(f"unknown type {kind!r}")  # pragma: no cover - guarded


def normalize_name(name: Any) -> str:
    """Normalise a company/person name for duplicate detection."""
    if name is None:
        return ""
    text = re.sub(r"[^a-z0-9 ]", " ", str(name).lower())
    suffixes = {"inc", "llc", "ltd", "corp", "corporation", "co", "company",
                "gmbh", "plc", "the"}
    tokens = [t for t in text.split() if t not in suffixes]
    return " ".join(tokens)


def normalize_key(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"[^a-z0-9]", "", str(value).lower())
