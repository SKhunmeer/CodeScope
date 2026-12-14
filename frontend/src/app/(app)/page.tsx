"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  StaleBanner,
} from "@/components/ui";
import { PullRequestRow } from "@/features/pull-requests/PullRequestRow";

function StatCard({ label, value, href }: { label: string; value: number; href?: string }) {
  const content = (
    <>
      <p className="text-sm text-neutral-500 dark:text-neutral-400">{label}</p>
      <p className="mt-1 text-3xl font-semibold tracking-tight">{value}</p>
    </>
  );
  return href ? (
    <Link href={href} className="block transition hover:-translate-y-0.5">
      <Card className="px-5 py-5">{content}</Card>
    </Link>
  ) : (
    <Card className="px-5 py-5">{content}</Card>
  );
}

function Dashboard({ orgId }: { orgId: string }) {
  const query = useQuery({
    queryKey: ["overview", orgId],
    queryFn: () => api.overview(orgId),
  });

  if (query.isPending) return <LoadingState />;
  if (query.isError)
    return (
      <>
        <PageHeader title="Dashboard" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const data = query.data;

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Live counts from the backend for your organization."
        actions={
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="rounded-full border border-neutral-300 px-4 py-2 text-sm font-medium transition hover:bg-neutral-100 dark:border-neutral-700 dark:hover:bg-neutral-800"
          >
            Refresh
          </button>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard label="GitHub installations" value={data.installations} href="/github" />
        <StatCard label="Repositories" value={data.repositories} href="/repositories" />
        <StatCard label="Open pull requests" value={data.open_pull_requests} />
        <StatCard label="Reviews completed" value={data.reviews_completed} />
        <StatCard label="Reviews failed" value={data.reviews_failed} />
        <StatCard label="Publications pending" value={data.publications_pending} href="/publications" />
        <StatCard label="Publications published" value={data.publications_published} href="/publications" />
        <StatCard
          label="Failed or superseded"
          value={data.publications_failed_or_superseded}
          href="/publications"
        />
      </div>

      <section className="mt-8">
        <h2 className="mb-3 text-base font-semibold">Recent pull requests</h2>
        {data.recent_pull_requests.length === 0 ? (
          <EmptyState
            title="No pull requests yet"
            message="When GitHub sends pull request events for your connected repositories, they will appear here."
          />
        ) : (
          <Card>
            <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
              {data.recent_pull_requests.map((pr) => (
                <PullRequestRow
                  key={pr.id}
                  orgId={orgId}
                  repoId=""
                  pr={pr}
                />
              ))}
            </ul>
          </Card>
        )}
      </section>
    </>
  );
}

export default function DashboardPage() {
  return <RequireAuth>{(orgId) => <Dashboard orgId={orgId} />}</RequireAuth>;
}
