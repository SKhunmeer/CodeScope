"""GitHub review summary building (Task 5).

Built only from persisted review data. No LLM call. Untrusted text
(filenames, titles, explanations) is escaped so repository content
cannot inject Markdown structure. The HTML comment marker carries
the review UUID for reconciliation; GitHub has no idempotency key.
"""

from __future__ import annotations

import re

SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")


def review_marker(review_id: object) -> str:
    return f"<!-- codescope-review:{review_id} -->"


def escape_md(text: str, *, limit: int = 2000) -> str:
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Strip HTML comments so untrusted text cannot forge the marker.
    value = re.sub(r"<!--.*?-->", "", value, flags=re.S)
    value = value.replace("\\", "\\\\").replace("`", "\\`")
    value = value.replace("[", "\\[").replace("]", "\\]")
    value = value.replace("<", "\\<").replace(">", "\\>")
    value = value.replace("|", "\\|")
    # Neutralize leading heading / list markers line by line.
    lines = []
    for line in value.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#") or stripped.startswith("- ") or stripped.startswith("* "):
            line = "\\" + stripped if stripped else line
        lines.append(line)
    value = "\n".join(lines)
    if len(value) > limit:
        value = value[:limit].rstrip() + "…"
    return value.strip()


def _severity_counts(findings: list[object]) -> dict[str, int]:
    counts = {s: 0 for s in SEVERITY_ORDER}
    for f in findings:
        sev = getattr(f, "severity", "")
        if sev in counts:
            counts[sev] += 1
    return counts


def build_review_summary(
    *,
    review: object,
    findings: list[object],
    fallback_ids: dict[str, str],
    inline_finding_ids: set[str],
    files_reviewed_names: list[str],
    files_skipped_names: list[str],
    sync_state: str,
    marker_review_id: object,
    max_chars: int = 60000,
) -> str:
    counts = _severity_counts(findings)
    total = len(findings)
    lines: list[str] = []
    lines.append("## CodeScope AI review")
    lines.append("")
    lines.append(f"Reviewed commit: `{getattr(review, 'reviewed_commit_sha', '')}`")
    lines.append(
        f"Findings: {total} "
        f"(critical {counts['critical']}, high {counts['high']}, "
        f"medium {counts['medium']}, low {counts['low']}, info {counts['info']})"
    )
    lines.append(
        "This review is informational. It does not approve or request changes."
    )
    ai_summary = getattr(review, "summary", None)
    if ai_summary:
        lines.append("")
        lines.append("### Summary")
        lines.append(escape_md(str(ai_summary), limit=3000))

    important = [
        f for f in findings
        if getattr(f, "severity", "") in ("critical", "high")
        and str(getattr(f, "id")) not in inline_finding_ids
    ]
    if important:
        lines.append("")
        lines.append("### Important findings")
        for f in important[:20]:
            lines.append(
                f"- **{escape_md(str(getattr(f, 'severity', '')))}** "
                f"{escape_md(str(getattr(f, 'title', '')))} "
                f"({escape_md(str(getattr(f, 'filename', '')))})"
            )

    fallback_findings = [
        f for f in findings if str(getattr(f, "id")) in fallback_ids
    ]
    if fallback_findings:
        lines.append("")
        lines.append("### Findings listed here (not inline)")
        lines.append(
            "These findings could not be placed on a diff line safely. "
            "They are kept here so nothing is lost."
        )
        for f in fallback_findings[:50]:
            reason = fallback_ids.get(str(getattr(f, "id")), "")
            lines.append(
                f"- **{escape_md(str(getattr(f, 'severity', '')))}** "
                f"{escape_md(str(getattr(f, 'title', '')))} — "
                f"`{escape_md(str(getattr(f, 'filename', '')))}`"
                + (f" ({escape_md(reason)})" if reason else "")
            )
            expl = getattr(f, "explanation", None)
            if expl:
                lines.append(f"  {escape_md(str(expl), limit=800)}")

    if files_reviewed_names:
        lines.append("")
        lines.append("### Files reviewed")
        lines.append(", ".join(f"`{escape_md(n)}`" for n in files_reviewed_names[:50]))
    if files_skipped_names:
        lines.append("")
        lines.append("### Files skipped")
        lines.append(", ".join(f"`{escape_md(n)}`" for n in files_skipped_names[:50]))
    if sync_state and sync_state not in ("complete", ""):
        lines.append("")
        lines.append(
            f"Note: file ingestion state was `{escape_md(sync_state)}` for this review."
        )
    lines.append("")
    lines.append(review_marker(marker_review_id))
    body = "\n".join(lines)
    if len(body) > max_chars:
        body = body[:max_chars].rstrip()
        # Keep the marker: reconciliation depends on it.
        marker = review_marker(marker_review_id)
        if marker not in body:
            body = (body[: max_chars - len(marker) - 1].rstrip() + "\n" + marker)
    return body


def finding_comment_body(finding: object) -> str:
    parts: list[str] = []
    sev = str(getattr(finding, "severity", "")).upper()
    title = escape_md(str(getattr(finding, "title", "")), limit=512)
    parts.append(f"**[{sev}] {title}**")
    expl = getattr(finding, "explanation", None)
    if expl:
        parts.append("")
        parts.append(escape_md(str(expl), limit=3000))
    fix = getattr(finding, "suggested_fix", None)
    if fix:
        parts.append("")
        parts.append("Suggested fix:")
        parts.append(escape_md(str(fix), limit=2000))
    return "\n".join(parts)[:60000]
