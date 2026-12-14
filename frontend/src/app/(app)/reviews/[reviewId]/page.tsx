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
        <PageHeader title="AI review" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const { review, publication } = query.data;

  return (
    <>
      <PageHeader
        title={`AI review — PR #${review.pr_number ?? "?"}`}
        description={review.repository_full_name ?? undefined}
        actions={
          <Link
            href={`/pull-requests/${review.pull_request_id}`}
            className="rounded-full border border-neutral-300 px-4 py-2 text-sm font-medium transition hover:bg-neutral-100 dark:border-neutral-700 dark:hover:bg-neutral-800"
          >
            ← Pull request
          </Link>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <section className="rounded-2xl border border-neutral-200 bg-white p-5 shadow-card dark:border-neutral-800 dark:bg-neutral-900">
            <div className="flex flex-wrap items-center gap-2">
              <ReviewStatusBadge status={review.status} />
              <PublicationBadge status={publication?.status} />
              {review.is_current_head ? (
                <span className="rounded-full bg-neutral-100 px-2.5 py-0.5 text-xs font-medium text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300">
                  current head
                </span>
              ) : (
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-700 ring-1 ring-inset ring-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:ring-amber-900">
                  reviewed an older commit
                </span>
              )}
            </div>

            <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Reviewed commit</dt>
                <dd className="mt-0.5 font-mono font-medium">{shortSha(review.reviewed_commit_sha)}</dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Provider / model</dt>
                <dd className="mt-0.5 font-medium">
                  {review.provider_name} · {review.model_name}
                </dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Prompt version</dt>
                <dd className="mt-0.5 font-medium">{review.prompt_version}</dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Findings</dt>
                <dd className="mt-0.5 font-medium">{review.finding_count}</dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Files reviewed / skipped</dt>
                <dd className="mt-0.5 font-medium">
                  {review.files_reviewed} / {review.files_skipped}
                </dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Reviewed at</dt>
                <dd className="mt-0.5 font-medium">{formatDateTime(review.reviewed_at)}</dd>
              </div>
            </dl>

            {review.summary ? (
              <div className="mt-5">
                <h3 className="text-sm font-medium text-neutral-700 dark:text-neutral-200">Summary</h3>
                <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-neutral-600 dark:text-neutral-300">
                  {review.summary}
                </p>
              </div>
            ) : null}
            {review.failure_reason ? (
              <p className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
                Failure reason: {review.failure_reason}
              </p>
            ) : null}
            <p className="mt-4 text-xs text-neutral-400">
              Limitations: findings cover only the files sent to the model (see files reviewed/skipped).
              A finding with no line range is file-level and cannot be posted as an inline comment.
            </p>
          </section>

          <section>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-base font-semibold">Findings ({visible.length})</h2>
              <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filter findings by severity">
                <button
                  type="button"
                  role="tab"
                  aria-selected={severityFilter === "all"}
                  onClick={() => setSeverityFilter("all")}
                  className={`rounded-full px-3 py-1.5 text-xs font-medium transition ${
                    severityFilter === "all"
                      ? "bg-neutral-900 text-white dark:bg-white dark:text-neutral-900"
                      : "border border-neutral-300 dark:border-neutral-700"
                  }`}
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
                    className={`transition ${
                      severityFilter === severity ? "opacity-100 ring-2 ring-neutral-400 ring-offset-1 dark:ring-offset-neutral-950" : "opacity-80 hover:opacity-100"
                    }`}
                  >
                    <SeverityBadge severity={severity} />
                    <span className="ml-1 text-xs text-neutral-500">({counts.get(severity)})</span>
                  </button>
                ))}
              </div>
            </div>

            {visible.length === 0 ? (
              <p className="rounded-2xl border border-dashed border-neutral-300 px-5 py-10 text-center text-sm text-neutral-500 dark:border-neutral-700 dark:text-neutral-400">
                No findings at this severity.
              </p>
            ) : (
              <div className="space-y-4">
                {visible.map((finding) => (
                  <FindingCard key={finding.id} finding={finding} />
                ))}
              </div>
            )}
          </section>
        </div>

        <aside className="space-y-6">
          <PublicationCard publication={publication} />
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
