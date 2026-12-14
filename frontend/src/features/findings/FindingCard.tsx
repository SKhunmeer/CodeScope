import type { Finding } from "@/lib/types";
import { Card, SeverityBadge } from "@/components/ui";

export function inlineLabel(finding: Finding): string {
  switch (finding.inline_status) {
    case "published_inline":
      return "Posted inline on GitHub";
    case "summary_only":
      return finding.inline_reason
        ? `Summary only (${finding.inline_reason.replace(/_/g, " ")})`
        : "Summary only";
    case "pending":
      return "Inline publication pending";
    case "not_attempted":
      return "Not attempted";
    default:
      return finding.inline_status;
  }
}

/**
 * One AI finding. Links to the file on GitHub when the review payload
 * includes a repository/PR context link base is not available here, so
 * we show the exact file + line target text (copyable) prominently.
 */
export function FindingCard({ finding }: { finding: Finding }) {
  const lineLabel =
    finding.line_start != null
      ? finding.line_end != null && finding.line_end !== finding.line_start
        ? `Lines ${finding.line_start}–${finding.line_end}`
        : `Line ${finding.line_start}`
      : "File-level finding";

  return (
    <Card className="px-5 py-5">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={finding.severity} />
        <span className="rounded-full bg-neutral-100 px-2.5 py-0.5 text-xs font-medium text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300">
          {finding.category.replace(/_/g, " ")}
        </span>
        <span className="text-xs text-neutral-400">confidence {finding.confidence}%</span>
        <span className="ml-auto text-xs text-neutral-500 dark:text-neutral-400">
          {inlineLabel(finding)}
        </span>
      </div>

      <h3 className="mt-3 font-medium text-neutral-900 dark:text-neutral-50">{finding.title}</h3>
      <p className="mt-1 font-mono text-xs text-neutral-500 dark:text-neutral-400">
        {finding.filename} · {lineLabel}
      </p>

      <div className="mt-4 space-y-3 text-sm leading-relaxed">
        <div>
          <p className="font-medium text-neutral-700 dark:text-neutral-200">Why it matters</p>
          <p className="mt-1 text-neutral-600 dark:text-neutral-300">{finding.explanation}</p>
        </div>
        {finding.evidence ? (
          <div>
            <p className="font-medium text-neutral-700 dark:text-neutral-200">Evidence</p>
            <pre className="mt-1 overflow-x-auto rounded-lg bg-neutral-100 px-3 py-2 font-mono text-xs text-neutral-800 dark:bg-neutral-800 dark:text-neutral-100">
              {finding.evidence}
            </pre>
          </div>
        ) : null}
        {finding.suggested_fix ? (
          <div>
            <p className="font-medium text-neutral-700 dark:text-neutral-200">Suggested fix</p>
            <p className="mt-1 text-neutral-600 dark:text-neutral-300">{finding.suggested_fix}</p>
          </div>
        ) : null}
      </div>
    </Card>
  );
}
