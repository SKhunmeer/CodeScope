"""Structured review output validation (Task 4).

The provider returns free text. Nothing from that text reaches the
database until it passes this module:

- The JSON shape is exact: a summary string and a findings list.
- Every finding field is type-checked, length-capped, and checked
  against the known severity/category/status sets.
- Findings must cite a file that was actually sent for review. A
  finding for any other file is dropped — the model cannot invent
  files, and a prompt-injected diff cannot get findings recorded
  against files outside the reviewed set.
- Findings with no title or explanation, or with a line range that
  does not parse, are dropped instead of failing the whole review:
  one bad finding must not lose the rest.
- Duplicate findings (same file, lines, severity, category, title)
  collapse to the highest-confidence copy.

Dropped findings are counted and logged by reason only. Raw provider
text is never logged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from codescope.ai.providers import AIProviderTransientError
from codescope.infrastructure.database.models.pull_request_review import (
    ALL_SEVERITIES,
    CATEGORIES,
)

_MAX_SUMMARY_LENGTH = 4000
_MAX_FINDINGS = 100
_MAX_TITLE_LENGTH = 512
_MAX_TEXT_LENGTH = 8000
_MAX_FILENAME_LENGTH = 1024


@dataclass(slots=True)
class ValidatedFinding:
    filename: str
    line_start: int | None
    line_end: int | None
    severity: str
    category: str
    title: str
    explanation: str
    evidence: str | None
    suggested_fix: str | None
    confidence: int


@dataclass(slots=True)
class ValidatedReview:
    summary: str
    findings: list[ValidatedFinding] = field(default_factory=list)
    dropped: int = 0
    drop_reasons: dict[str, int] = field(default_factory=dict)


def _drop(review: ValidatedReview, reason: str) -> None:
    review.dropped += 1
    review.drop_reasons[reason] = review.drop_reasons.get(reason, 0) + 1


def _as_text(value: Any, *, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:max_length]


def _as_optional_text(value: Any, *, max_length: int) -> str | None:
    if value is None:
        return None
    return _as_text(value, max_length=max_length)


def _as_line(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    return None


def _as_confidence(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if 0 <= value <= 100:
            return value
        return None
    if isinstance(value, float):
        rounded = round(value)
        if 0 <= rounded <= 100:
            return int(rounded)
    return None


def validate_review_output(
    data: dict[str, Any],
    *,
    reviewed_filenames: list[str],
) -> ValidatedReview:
    """Validate parsed provider JSON into persistable findings.

    Raises AIProviderTransientError only when the top-level shape is
    unusable (not an object with a findings list). Individual bad
    findings are dropped with a counted reason.
    """
    if not isinstance(data, dict):
        raise AIProviderTransientError("AI provider output is not a JSON object")
    raw_findings = data.get("findings")
    if not isinstance(raw_findings, list):
        raise AIProviderTransientError("AI provider output missing findings list")
    summary = _as_text(data.get("summary"), max_length=_MAX_SUMMARY_LENGTH) or ""

    allowed_files = set(reviewed_filenames)
    review = ValidatedReview(summary=summary)
    seen: dict[tuple[str, int | None, int | None, str, str, str], ValidatedFinding] = {}

    for item in raw_findings[:_MAX_FINDINGS]:
        if not isinstance(item, dict):
            _drop(review, "not_an_object")
            continue
        filename = _as_text(item.get("filename"), max_length=_MAX_FILENAME_LENGTH)
        if filename is None:
            _drop(review, "missing_filename")
            continue
        if filename not in allowed_files:
            _drop(review, "unreviewed_file")
            continue
        severity = item.get("severity")
        if severity not in ALL_SEVERITIES:
            _drop(review, "bad_severity")
            continue
        category = item.get("category")
        if category not in CATEGORIES:
            _drop(review, "bad_category")
            continue
        title = _as_text(item.get("title"), max_length=_MAX_TITLE_LENGTH)
        explanation = _as_text(item.get("explanation"), max_length=_MAX_TEXT_LENGTH)
        if title is None or explanation is None:
            _drop(review, "missing_text")
            continue
        confidence = _as_confidence(item.get("confidence"))
        if confidence is None:
            _drop(review, "bad_confidence")
            continue
        line_start = _as_line(item.get("line_start"))
        line_end = _as_line(item.get("line_end"))
        if line_start is not None and line_end is not None and line_end < line_start:
            _drop(review, "bad_line_range")
            continue

        finding = ValidatedFinding(
            filename=filename,
            line_start=line_start,
            line_end=line_end,
            severity=str(severity),
            category=str(category),
            title=title,
            explanation=explanation,
            evidence=_as_optional_text(item.get("evidence"), max_length=_MAX_TEXT_LENGTH),
            suggested_fix=_as_optional_text(item.get("suggested_fix"), max_length=_MAX_TEXT_LENGTH),
            confidence=confidence,
        )
        key = (filename, line_start, line_end, finding.severity, finding.category, title.lower())
        previous = seen.get(key)
        if previous is not None:
            _drop(review, "duplicate")
            if finding.confidence > previous.confidence:
                seen[key] = finding
            continue
        seen[key] = finding

    review.findings = list(seen.values())
    return review


__all__ = ["ValidatedFinding", "ValidatedReview", "validate_review_output"]
