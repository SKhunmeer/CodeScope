import type { Finding } from "@/lib/types";
import { SeverityBadge } from "@/components/ui";

export function inlineLabel(finding: Finding): string {
  switch (finding.inline_status) {
    case "published_inline":
      return "Posted inline on GitHub";
    case "summary_only":
      return finding.inline_reason
        ? `Summary only · ${finding.inline_reason.replace(/_/g, " ")}`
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
 * One AI finding presented like a code-review comment, in the style of
 * the Graphite reference: a file header bar with the file path, tidy
 * severity/category/confidence meta, explanation, evidence as a code
 * block, and a suggested fix. Data comes only from the finding row.
 */
export function FindingCard({ finding }: { finding: Finding }) {
  const lineLabel =
    finding.line_start != null
      ? finding.line_end != null && finding.line_end !== finding.line_start
        ? `:${finding.line_start}–${finding.line_end}`
        : `:${finding.line_start}`
      : "";

  return (
    <article className="overflow-hidden rounded-lg border border-zinc-200 bg-white dark:border-white/10 dark:bg-ink-900">
      {/* File header bar */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-zinc-200 bg-zinc-50 px-4 py-2 dark:border-white/10 dark:bg-white/[0.03]">
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-zinc-700 dark:text-zinc-300" title={finding.filename}>
          {finding.filename}
          <span className="text-blue-600 dark:text-blue-400">{lineLabel}</span>
        </span>
        <SeverityBadge severity={finding.severity} />
        <span className="text-xs capitalize text-zinc-500 dark:text-zinc-400">
          {finding.category.replace(/_/g, " ")}
        </span>
      </div>

      <div className="px-4 py-3.5 sm:px-5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h3 className="text-[15px] font-medium leading-6 text-zinc-900 dark:text-zinc-50">{finding.title}</h3>
          <span className="text-xs text-zinc-400 dark:text-zinc-500">confidence {finding.confidence}%</span>
          <span className="ml-auto text-xs text-zinc-400 dark:text-zinc-500">{inlineLabel(finding)}</span>
        </div>

        <div className="mt-2.5 space-y-3 text-sm leading-relaxed">
          <p className="text-zinc-700 dark:text-zinc-300">{finding.explanation}</p>
          {finding.evidence ? (
            <div>
              <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">Evidence</p>
              <pre className="mt-1.5 overflow-x-auto rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 font-mono text-xs leading-relaxed text-zinc-800 dark:border-white/10 dark:bg-black/40 dark:text-zinc-200">
                {finding.evidence}
              </pre>
            </div>
          ) : null}
          {finding.suggested_fix ? (
            <div>
              <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">Suggested fix</p>
              <p className="mt-1 text-zinc-700 dark:text-zinc-300">{finding.suggested_fix}</p>
            </div>
          ) : null}
        </div>
      </div>
    </article>
  );
}
