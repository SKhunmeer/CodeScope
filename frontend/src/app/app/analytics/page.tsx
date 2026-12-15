"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  PublicationBadge,
  ReviewStatusBadge,
  SeverityBadge,
  StaleBanner,
} from "@/components/ui";

/** Small honest bar: width is a share of the given total. No invented data. */
function Bar({ label, value, total }: { label: string; value: number; total: number }) {
  const pct = total > 0 ? Math.round((value / total) * 100) : 0;
  return (
    <div className="flex items-center gap-3 py-1.5 text-sm">
      <span className="w-36 shrink-0 truncate text-zinc-600 dark:text-zinc-400">{label}</span>
      <span className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-zinc-100 dark:bg-white/[0.06]">
        <span className="block h-full rounded-full bg-blue-500" style={{ width: `${pct}%` }} />
      </span>
      <span className="w-16 shrink-0 text-right font-mono text-xs text-zinc-500 dark:text-zinc-400">
        {value} · {pct}%
      </span>
    </div>
  );
}

function Analytics({ orgId }: { orgId: string }) {
  const query = useQuery({ queryKey: ["overview", orgId], queryFn: () => api.overview(orgId) });
  const pubs = useQuery({
    queryKey: ["publications", orgId, "", 100, 0],
    queryFn: () => api.publications(orgId, { limit: 100, offset: 0 }),
  });

  if (query.isPending || pubs.isPending) return <LoadingState label="Loading analytics…" />;
  const error = query.error ?? pubs.error;
  if (error)
    return (
      <>
        <PageHeader title="Analytics" eyebrow="Workspace" />
        <ErrorState error={error} onRetry={() => { void query.refetch(); void pubs.refetch(); }} />
      </>
    );

  const data = query.data;
  if (!data) return <LoadingState label="Loading analytics…" />;
  const items = pubs.data?.items ?? [];
  const totalPubs = data.publications_published + data.publications_pending + data.publications_failed_or_superseded;
  const reviewTotal = data.reviews_completed + data.reviews_failed;

  const recent = data.recent_pull_requests;
  const recentReviewed = recent.filter((pr) => pr.latest_review_id).length;

  const byStatus = new Map<string, number>();
  for (const p of items) byStatus.set(p.status, (byStatus.get(p.status) ?? 0) + 1);

  return (
    <>
      <PageHeader
        title="Analytics"
        eyebrow="Workspace"
        description="Real counts from the backend. Breakdowns below use the latest 100 publications and the most recent pull requests — the API has no time-series endpoint, so no trend lines are invented."
      />
      <StaleBanner isStale={query.isStale || pubs.isStale} onRefresh={() => { void query.refetch(); void pubs.refetch(); }} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          { label: "Repositories", value: data.repositories },
          { label: "Open pull requests", value: data.open_pull_requests },
          { label: "Reviews completed", value: data.reviews_completed },
          { label: "Reviews failed", value: data.reviews_failed },
          { label: "Publications published", value: data.publications_published },
          { label: "Publications pending", value: data.publications_pending },
          { label: "Failed / superseded", value: data.publications_failed_or_superseded },
          { label: "Recent PRs with review", value: recentReviewed },
        ].map((s) => (
          <Panel key={s.label} className="px-4 py-4">
            <p className="text-xs font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">{s.label}</p>
            <p className="mt-1.5 font-mono text-2xl font-semibold leading-none text-zinc-900 dark:text-zinc-50">{s.value}</p>
          </Panel>
        ))}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <section aria-labelledby="pub-heading">
          <h2 id="pub-heading" className="mb-2 text-sm font-semibold tracking-tight">Publications by status</h2>
          <Panel className="px-4 py-3">
            {totalPubs === 0 ? (
              <p className="py-2 text-sm text-zinc-500 dark:text-zinc-400">No publications yet.</p>
            ) : (
              <>
                <Bar label="Published" value={data.publications_published} total={totalPubs} />
                <Bar label="Pending / in flight" value={data.publications_pending} total={totalPubs} />
                <Bar label="Failed / superseded" value={data.publications_failed_or_superseded} total={totalPubs} />
                <p className="mt-3 border-t border-zinc-100 pt-3 text-xs text-zinc-400 dark:border-white/[0.06] dark:text-zinc-500">
                  Totals from the overview API. Detail rows: latest {items.length} of {pubs.data?.total ?? 0} publications.
                </p>
              </>
            )}
          </Panel>
        </section>

        <section aria-labelledby="rev-heading">
          <h2 id="rev-heading" className="mb-2 text-sm font-semibold tracking-tight">Review outcomes</h2>
          <Panel className="px-4 py-3">
            {reviewTotal === 0 ? (
              <p className="py-2 text-sm text-zinc-500 dark:text-zinc-400">No reviews yet.</p>
            ) : (
              <>
                <Bar label="Completed" value={data.reviews_completed} total={reviewTotal} />
                <Bar label="Failed" value={data.reviews_failed} total={reviewTotal} />
                <div className="mt-3 flex flex-wrap gap-4 border-t border-zinc-100 pt-3 dark:border-white/[0.06]">
                  <ReviewStatusBadge status="completed" />
                  <ReviewStatusBadge status="failed" />
                </div>
              </>
            )}
          </Panel>
        </section>

        <section aria-labelledby="sample-heading">
          <h2 id="sample-heading" className="mb-2 text-sm font-semibold tracking-tight">
            Recent pull requests ({recent.length}) — review state sample
          </h2>
          {recent.length === 0 ? (
            <EmptyState title="No pull requests yet" message="Pull requests will appear here after GitHub sends events for your connected repositories." />
          ) : (
            <Panel>
              <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                {recent.map((pr) => (
                  <li key={pr.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm">
                    <Link href={`/app/pull-requests/${pr.id}`} className="min-w-0 truncate font-medium text-zinc-800 hover:text-blue-600 dark:text-zinc-200 dark:hover:text-blue-400">
                      #{pr.github_pr_number} {pr.title}
                    </Link>
                    <span className="flex shrink-0 items-center gap-3">
                      <ReviewStatusBadge status={pr.review_status} />
                      <PublicationBadge status={pr.publication_status} />
                    </span>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
        </section>

        <section aria-labelledby="detail-heading">
          <h2 id="detail-heading" className="mb-2 text-sm font-semibold tracking-tight">Publication detail (latest 100)</h2>
          {items.length === 0 ? (
            <EmptyState title="No publication attempts yet" message="When an AI review is created, its GitHub publication attempt will appear here." />
          ) : (
            <Panel>
              <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                {Array.from(byStatus.entries()).map(([status, count]) => (
                  <li key={status} className="flex items-center justify-between px-4 py-2.5 text-sm">
                    <PublicationBadge status={status} />
                    <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">{count}</span>
                  </li>
                ))}
              </ul>
              <p className="border-t border-zinc-100 px-4 py-3 text-xs text-zinc-400 dark:border-white/[0.06] dark:text-zinc-500">
                Severity breakdown is inside each AI review. Open{" "}
                <Link href="/app/reviews" className="font-medium text-blue-600 hover:underline dark:text-blue-400">AI Reviews</Link>{" "}
                to see findings by severity. <SeverityBadge severity="critical" />
              </p>
            </Panel>
          )}
        </section>
      </div>
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <Analytics orgId={orgId} />}</RequireAuth>;
}
