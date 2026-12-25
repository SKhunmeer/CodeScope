"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  PublicationBadge,
  ReviewStatusBadge,
  SeverityBadge,
  StaleBanner,
  formatDateTime,
  shortSha,
} from "@/components/ui";
import { FindingCard } from "@/features/findings/FindingCard";
import { PublicationCard } from "@/features/reviews/PublicationCard";

const SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"] as const;

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5 text-sm">
      <dt className="shrink-0 text-zinc-500 dark:text-zinc-400">{label}</dt>
      <dd className="text-right font-medium text-zinc-800 dark:text-zinc-100">{children}</dd>
    </div>
  );
}

function ReviewPage({ orgId, reviewId }: { orgId: string; reviewId: string }) {
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const query = useQuery({
    queryKey: ["review", orgId, reviewId],
    queryFn: () => api.review(orgId, reviewId),
  });

  const sorted = useMemo(() => {
    const findings = query.data?.findings ?? [];
    const rank = (s: string) => {
      const i = (SEVERITY_ORDER as readonly string[]).indexOf(s);
      return i === -1 ? 99 : i;
    };
    return [...findings].sort((a, b) => rank(a.severity) - rank(b.severity));
  }, [query.data]);

  const visible =
    severityFilter === "all" ? sorted : sorted.filter((f) => f.severity === severityFilter);

  const counts = useMemo(() => {
    const map = new Map<string, number>();
    for (const f of query.data?.findings ?? []) map.set(f.severity, (map.get(f.severity) ?? 0) + 1);
    return map;
  }, [query.data]);

  if (query.isPending) return <LoadingState label="Loading AI review…" />;
  if (query.isError)
    return (
      <>
        <PageHeader title="AI review" eyebrow="AI Reviews" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const { review, publication } = query.data;

  return (
    <>
      <PageHeader
        title={`PR #${review.pr_number ?? "?"} — AI review`}
        eyebrow="AI Reviews"
        description={review.repository_full_name ?? undefined}
        actions={
          <Link
            href={`/app/pull-requests/${review.pull_request_id}`}
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-white/15 dark:text-zinc-200 dark:hover:bg-white/[0.04]"
          >
            ← Pull request
          </Link>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      {/* Split review view (Graphite-style): findings left, summary panel right */}
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_320px]">
        <section aria-labelledby="findings-heading" className="min-w-0">
          <Panel className="mb-4 px-4 py-4 sm:px-5">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <ReviewStatusBadge status={review.status} />
              <PublicationBadge status={publication?.status} />
              {review.is_current_head ? (
                <span className="text-xs text-zinc-400 dark:text-zinc-500">on current head</span>
              ) : (
                <span className="text-xs text-amber-600 dark:text-amber-400">reviewed an older commit</span>
              )}
              <span className="ml-auto font-mono text-xs text-zinc-400 dark:text-zinc-500">{shortSha(review.reviewed_commit_sha)}</span>
            </div>
            {review.summary ? (
              <p className="mt-3.5 whitespace-pre-wrap text-[15px] leading-relaxed text-zinc-800 dark:text-zinc-200">{review.summary}</p>
            ) : null}
            {review.failure_reason ? (
              <p className="mt-3.5 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-500/20 dark:bg-red-950/20 dark:text-red-300">
                Failure reason: {review.failure_reason}
              </p>
            ) : null}
          </Panel>

          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h2 id="findings-heading" className="text-sm font-semibold tracking-tight">Findings ({visible.length})</h2>
            <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Filter findings by severity">
              <button
                type="button"
                role="tab"
                aria-selected={severityFilter === "all"}
                onClick={() => setSeverityFilter("all")}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${severityFilter === "all" ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-white/[0.04]"}`}
              >
                All ({query.data.findings.length})
              </button>
              {SEVERITY_ORDER.filter((s) => counts.has(s)).map((severity) => (
                <button
                  key={severity}
                  type="button"
                  role="tab"
                  aria-selected={severityFilter === severity}
                  onClick={() => setSeverityFilter(severity)}
                  className={`rounded-md px-2 py-1 transition ${severityFilter === severity ? "bg-zinc-100 ring-1 ring-zinc-300 dark:bg-white/10 dark:ring-white/20" : "hover:bg-zinc-100 dark:hover:bg-white/[0.04]"}`}
                >
                  <SeverityBadge severity={severity} />
                  <span className="ml-1 text-xs text-zinc-400 dark:text-zinc-500">{counts.get(severity)}</span>
                </button>
              ))}
            </div>
          </div>

          {visible.length === 0 ? (
            <Panel className="border-dashed px-5 py-10 text-center text-sm text-zinc-500 dark:text-zinc-400">No findings at this severity.</Panel>
          ) : (
            <div className="space-y-3.5">
              {visible.map((finding) => (
                <FindingCard key={finding.id} finding={finding} />
              ))}
            </div>
          )}
        </section>

        <aside className="space-y-4 lg:sticky lg:top-6">
          <Panel className="px-4 py-3">
            <h2 className="text-sm font-semibold tracking-tight">Review details</h2>
            <dl className="mt-2 divide-y divide-zinc-100 dark:divide-white/[0.06]">
              <Row label="Provider / model">{review.provider_name} · {review.model_name}</Row>
              <Row label="Prompt version">{review.prompt_version}</Row>
              <Row label="Findings">{review.finding_count}</Row>
              <Row label="Files reviewed / skipped">{review.files_reviewed} / {review.files_skipped}</Row>
              <Row label="Repository context">
                {review.rag_enabled
                  ? `${review.rag_chunk_count} code chunk${review.rag_chunk_count === 1 ? "" : "s"} retrieved`
                  : "Not used"}
              </Row>
              <Row label="Reviewed at">{formatDateTime(review.reviewed_at)}</Row>
              <Row label="Commit"><span className="font-mono text-[13px]">{shortSha(review.reviewed_commit_sha)}</span></Row>
            </dl>
            <p className="mt-3 border-t border-zinc-100 pt-3 text-xs leading-relaxed text-zinc-400 dark:border-white/[0.06] dark:text-zinc-500">
              Findings cover only the files sent to the model. A finding with no line range is file-level and cannot be posted as an inline comment.
            </p>
          </Panel>
          {review.rag_enabled && review.rag_sources && review.rag_sources.length > 0 ? (
            <Panel className="px-4 py-3">
              <h2 className="text-sm font-semibold tracking-tight">Retrieved repository context</h2>
              <p className="mt-1 text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
                Code chunks added to the review prompt. Similarity is the vector match score.
              </p>
              <ul className="mt-2 divide-y divide-zinc-100 text-xs dark:divide-white/[0.06]">
                {review.rag_sources.map((source) => (
                  <li key={source.chunk_id} className="py-2">
                    <p className="truncate font-mono text-[12px] text-zinc-800 dark:text-zinc-100">
                      {source.file_path}:{source.start_line}-{source.end_line}
                    </p>
                    <p className="mt-0.5 text-zinc-500 dark:text-zinc-400">
                      {source.symbol ? `${source.symbol} · ` : ""}
                      similarity {typeof source.similarity === "number" ? source.similarity.toFixed(3) : "—"}
                    </p>
                  </li>
                ))}
              </ul>
            </Panel>
          ) : null}
          <PublicationCard publication={publication} />
          <Link href="/app/history" className="block text-center text-xs font-medium text-blue-600 hover:underline dark:text-blue-400">
            See this review in Review History →
          </Link>
        </aside>
      </div>
    </>
  );
}

export default function Page() {
  const params = useParams<{ reviewId: string }>();
  const reviewId = params.reviewId;
  return (
    <RequireAuth>
      {(orgId) =>
        reviewId ? <ReviewPage orgId={orgId} reviewId={reviewId} /> : <LoadingState label="Loading review…" />
      }
    </RequireAuth>
  );
}
