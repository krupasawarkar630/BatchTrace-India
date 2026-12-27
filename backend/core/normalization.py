"""Safe, non-fabricating metadata and date normalization for BatchTrace India.

Preserves original source values whenever normalization changes formatting or
fails. Never guesses ambiguous dates (such as DD/MM/YYYY vs MM/DD/YYYY) and
reuses the single batch-number normalizer from `ingestion.batch_extractor`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re
from typing import Optional

_WHITESPACE_RE = re.compile(r"\s+")
_BATCH_NORM_STRIP_RE = re.compile(r"[\s\-_/.,]+")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]")
_BATCH_PLACEHOLDERS = frozenset(
    {
        "",
        "-",
        "--",
        "na",
        "n/a",
        "nil",
        "none",
        "null",
        "unknown",
        "not available",
        "not mentioned",
        "not known",
        "not specified",
        "tba",
        "tbd",
        "?",
    }
)


def normalize_batch_number(original: Optional[str]) -> Optional[str]:
    """Create an uppercase alphanumeric search value without altering original text.

    Returns None when input is blank, a known placeholder (e.g. 'N/A', 'NIL'),
    or contains no alphanumeric characters.
    """
    if original is None:
        return None
    cleaned = _WHITESPACE_RE.sub(" ", original).strip()
    if cleaned.lower() in _BATCH_PLACEHOLDERS:
        return None
    compact = _BATCH_NORM_STRIP_RE.sub("", cleaned).upper()
    if not compact or not _NON_ALNUM_RE.sub("", compact):
        return None
    return compact
_ISO_DAY_RE = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})[-/](\d{2})$")
_SLASH_DMY_MDY_RE = re.compile(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")
_MONTH_YEAR_NUMERIC_RE = re.compile(r"^(\d{1,2})[-/](\d{4})$")
_DMY_TEXT_RE = re.compile(r"^(\d{1,2})[\s\-]+([A-Za-z]+)[\s\-]+(\d{4})$")
_MONTH_YEAR_TEXT_RE = re.compile(r"^([A-Za-z]+)[\s\-/]+(\d{4})$")

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


@dataclass(frozen=True)
class NormalizedDateResult:
    """Result of safe date parsing preserving the original text verbatim."""

    original: Optional[str]
    normalized: Optional[str]
    precision: Optional[str] = None  # "day" | "month" | None
    parse_error: Optional[str] = None


def normalize_whitespace(value: Optional[str]) -> Optional[str]:
    """Collapse internal whitespace and strip; return None when blank/absent."""
    if value is None:
        return None
    cleaned = _WHITESPACE_RE.sub(" ", value).strip()
    return cleaned if cleaned else None


def normalize_date(value: Optional[str]) -> NormalizedDateResult:
    """Safely normalize unambiguous dates without guessing ambiguous formats.

    Supported unambiguous formats:
    - YYYY-MM-DD, YYYY/MM/DD -> YYYY-MM-DD (precision="day")
    - DD-Mon-YYYY, DD Mon YYYY, DD Month YYYY -> YYYY-MM-DD (precision="day")
    - DD/MM/YYYY or DD-MM-YYYY when the first number > 12 and second <= 12 -> YYYY-MM-DD
    - MM/DD/YYYY or MM-DD-YYYY when the second number > 12 and first <= 12 -> YYYY-MM-DD
    - YYYY-MM, YYYY/MM -> YYYY-MM (precision="month")
    - MM/YYYY, MM-YYYY -> YYYY-MM (precision="month")
    - Mon YYYY, Month YYYY, Mon-YYYY -> YYYY-MM (precision="month")

    Ambiguous numeric dates (e.g., 03/04/2026) and invalid calendar dates
    return normalized=None with an explicit parse_error and original preserved.
    """
    if value is None:
        return NormalizedDateResult(original=None, normalized=None)

    original = value
    cleaned = normalize_whitespace(value)
    if cleaned is None:
        return NormalizedDateResult(original=original, normalized=None)

    match = _ISO_DAY_RE.fullmatch(cleaned)
    if match:
        year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        try:
            parsed = date(year, month, day)
        except ValueError:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid calendar date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=parsed.isoformat(),
            precision="day",
        )

    match = _ISO_MONTH_RE.fullmatch(cleaned)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if not 1 <= month <= 12:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid month in date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=f"{year:04d}-{month:02d}",
            precision="month",
        )

    match = _MONTH_YEAR_NUMERIC_RE.fullmatch(cleaned)
    if match:
        month, year = int(match.group(1)), int(match.group(2))
        if not 1 <= month <= 12:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid month in MM/YYYY date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=f"{year:04d}-{month:02d}",
            precision="month",
        )

    match = _SLASH_DMY_MDY_RE.fullmatch(cleaned)
    if match:
        first, second, year = (
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
        )
        if first <= 12 and second <= 12:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=(
                    f"Ambiguous numeric date '{cleaned}' "
                    "(cannot distinguish DD/MM/YYYY from MM/DD/YYYY)."
                ),
            )
        if first > 12 and second <= 12:
            day, month = first, second
        elif second > 12 and first <= 12:
            month, day = first, second
        else:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid calendar date: '{cleaned}'.",
            )
        try:
            parsed = date(year, month, day)
        except ValueError:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid calendar date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=parsed.isoformat(),
            precision="day",
        )

    match = _DMY_TEXT_RE.fullmatch(cleaned)
    if match:
        day, month_name, year = (
            int(match.group(1)),
            match.group(2).lower(),
            int(match.group(3)),
        )
        month = _MONTH_NAMES.get(month_name)
        if month is None:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Unrecognized month name in date: '{cleaned}'.",
            )
        try:
            parsed = date(year, month, day)
        except ValueError:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Invalid calendar date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=parsed.isoformat(),
            precision="day",
        )

    match = _MONTH_YEAR_TEXT_RE.fullmatch(cleaned)
    if match:
        month_name, year = match.group(1).lower(), int(match.group(2))
        month = _MONTH_NAMES.get(month_name)
        if month is None:
            return NormalizedDateResult(
                original=original,
                normalized=None,
                parse_error=f"Unrecognized month name in date: '{cleaned}'.",
            )
        return NormalizedDateResult(
            original=original,
            normalized=f"{year:04d}-{month:02d}",
            precision="month",
        )

    return NormalizedDateResult(
        original=original,
        normalized=None,
        parse_error=f"Unrecognized date format: '{cleaned}'.",
    )


def normalize_alert_month(value: Optional[str]) -> NormalizedDateResult:
    """Normalize an alert month label to YYYY-MM while preserving original text."""
    result = normalize_date(value)
    if result.normalized is None:
        return result
    if result.precision == "month":
        return result
    return NormalizedDateResult(
        original=result.original,
        normalized=result.normalized[:7],
        precision="month",
    )


__all__ = [
    "NormalizedDateResult",
    "normalize_alert_month",
    "normalize_batch_number",
    "normalize_date",
    "normalize_whitespace",
]
