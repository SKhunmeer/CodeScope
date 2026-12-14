"""Diff position mapping for GitHub inline comments (Task 5).

Parses a stored unified-diff patch. Added and context lines map to the
RIGHT side; deleted lines map to LEFT. A finding's line claims are
verified against the patch, never trusted. Unmappable findings fall
back to the summary with a fixed reason code and are never dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

REASON_UNKNOWN_FILE = "unknown_file"
REASON_FILE_REMOVED = "file_removed"
REASON_PATCH_MISSING = "patch_missing"
REASON_NO_LINE = "no_line_in_finding"
REASON_LINE_NOT_IN_DIFF = "line_not_in_diff"
REASON_UNSUPPORTED_SIDE = "unsupported_side"


@dataclass(slots=True)
class MappedComment:
    finding_id: str
    path: str
    line: int
    side: str  # RIGHT or LEFT


@dataclass(slots=True)
class FallbackFinding:
    finding_id: str
    reason: str


@dataclass(slots=True)
class DiffMapResult:
    inline: list[MappedComment]
    fallback: list[FallbackFinding]


def _side_lines(patch: str) -> tuple[set[int], set[int]]:
    """Return (right_lines, left_lines) present in the patch."""
    right: set[int] = set()
    left: set[int] = set()
    old_line = 0
    new_line = 0
    in_hunk = False
    for raw in patch.splitlines():
        if raw.startswith("@@"):
            m = _HUNK_RE.match(raw)
            if not m:
                in_hunk = False
                continue
            old_line = int(m.group(1))
            new_line = int(m.group(3))
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            right.add(new_line)
            new_line += 1
        elif raw.startswith("-"):
            left.add(old_line)
            old_line += 1
        elif raw.startswith(" ") or raw == "":
            right.add(new_line)
            left.add(old_line)
            new_line += 1
            old_line += 1
        else:
            # Unexpected line inside hunk: stop trusting this hunk.
            in_hunk = False
    return right, left


@dataclass(slots=True)
class FilePatch:
    filename: str
    status: str  # added | modified | removed | renamed
    patch: str | None
    patch_missing: bool
    previous_filename: str | None = None


def map_findings(
    findings: list[object],
    files_by_name: dict[str, FilePatch],
    *,
    max_inline: int,
) -> DiffMapResult:
    """Map findings to inline comments or summary fallback.

    Finding objects need: id, filename, line_start, line_end.
    Prefer RIGHT side (added/context). Use LEFT only for a deleted
    line. A range maps to its first mappable line.
    """
    inline: list[MappedComment] = []
    fallback: list[FallbackFinding] = []
    cache: dict[str, tuple[set[int], set[int]] | None] = {}

    for finding in findings:
        fid = str(getattr(finding, "id"))
        filename = getattr(finding, "filename", "") or ""
        fp = files_by_name.get(filename)
        if fp is None:
            # Renamed files: the finding may use the previous name.
            for cand in files_by_name.values():
                if cand.previous_filename == filename:
                    fp = cand
                    filename = cand.filename
                    break
        if fp is None:
            fallback.append(FallbackFinding(fid, REASON_UNKNOWN_FILE))
            continue
        if fp.status == "removed":
            fallback.append(FallbackFinding(fid, REASON_FILE_REMOVED))
            continue
        if fp.patch_missing or not fp.patch:
            fallback.append(FallbackFinding(fid, REASON_PATCH_MISSING))
            continue
        line_start = getattr(finding, "line_start", None)
        line_end = getattr(finding, "line_end", None)
        if line_start is None:
            fallback.append(FallbackFinding(fid, REASON_NO_LINE))
            continue
        if filename not in cache:
            try:
                cache[filename] = _side_lines(fp.patch or "")
            except Exception:  # noqa: BLE001 - unparseable patch: safe fallback
                cache[filename] = None
        sides = cache[filename]
        if sides is None:
            fallback.append(FallbackFinding(fid, REASON_PATCH_MISSING))
            continue
        right, left = sides
        end = line_end if line_end is not None and line_end >= line_start else line_start
        mapped: tuple[int, str] | None = None
        for ln in range(int(line_start), int(end) + 1):
            if ln in right:
                mapped = (ln, "RIGHT")
                break
        if mapped is None:
            for ln in range(int(line_start), int(end) + 1):
                if ln in left:
                    mapped = (ln, "LEFT")
                    break
        if mapped is None:
            fallback.append(FallbackFinding(fid, REASON_LINE_NOT_IN_DIFF))
            continue
        if len(inline) >= max_inline:
            fallback.append(FallbackFinding(fid, "over_comment_cap"))
            continue
        inline.append(MappedComment(fid, fp.filename, mapped[0], mapped[1]))
    return DiffMapResult(inline=inline, fallback=fallback)
