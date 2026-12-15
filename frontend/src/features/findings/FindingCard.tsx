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
 * One AI finding as a structured row: severity and category, a mono
 * file:line target, explanation, evidence, and suggested fix.
 */
export function FindingCard({ finding }: { finding: Finding }) {
  const lineLabel =
    finding.line_start != null
      ? finding.line_end != null && finding.line_end !== finding.line_start
        ? `:${finding.line_start}–${finding.line_end}`
        : `:${finding.line_start}`
      : "";

  return (
    <article className="px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <SeverityBadge severity={finding.severity} />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          {finding.category.replace(/_/g, " ")}
        </span>
        <span className="text-xs text-zinc-400 dark:text-zinc-500">confidence {finding.confidence}%</span>
        <span className="ml-auto text-xs text-zinc-400 dark:text-zinc-500">{inlineLabel(finding)}</span>
      </div>

      <h3 className="mt-2.5 text-[15px] font-medium leading-6 text-zinc-900 dark:text-zinc-50">
        {finding.title}
      </h3>
      <p className="mt-1 break-all font-mono text-xs text-zinc-500 dark:text-zinc-400">
        {finding.filename}
        <span className="text-blue-600 dark:text-blue-400">{lineLabel}</span>
      </p>

      <div className="mt-3 space-y-3.5 text-sm leading-relaxed">
        <div>
          <p className="text-xs font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">
            Why it matters
          </p>
          <p className="mt-1 text-zinc-700 dark:text-zinc-300">{finding.explanation}</p>
        </div>
        {finding.evidence ? (
          <div>
            <p className="text-xs font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">
              Evidence
            </p>
            <pre className="mt-1.5 overflow-x-auto rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 font-mono text-xs leading-relaxed text-zinc-800 dark:border-white/10 dark:bg-black/30 dark:text-zinc-200">
              {finding.evidence}
            </pre>
          </div>
        ) : null}
        {finding.suggested_fix ? (
          <div>
            <p className="text-xs font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">
              Suggested fix
            </p>
            <p className="mt-1 text-zinc-700 dark:text-zinc-300">{finding.suggested_fix}</p>
          </div>
        ) : null}
      </div>
    </article>
  );
}
