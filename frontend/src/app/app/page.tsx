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
  StaleBanner,
} from "@/components/ui";
import { PullRequestRow } from "@/features/pull-requests/PullRequestRow";

function CountLine({ label, value, href }: { label: string; value: number; href?: string }) {
  const body = (
    <>
      <span className="text-zinc-600 dark:text-zinc-400">{label}</span>
      <span className="font-mono text-sm font-medium text-zinc-900 dark:text-zinc-50">{value}</span>
    </>
  );
  return href ? (
    <Link
      href={href}
      className="flex items-center justify-between rounded-md px-2 py-1.5 text-sm transition hover:bg-zinc-100 dark:hover:bg-white/[0.04]"
    >
      {body}
    </Link>
  ) : (
    <div className="flex items-center justify-between px-2 py-1.5 text-sm">{body}</div>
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
        <PageHeader title="Overview" eyebrow="Workspace" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const data = query.data;
  const attention: { label: string; value: number; href: string }[] = [];
  if (data.publications_pending > 0)
    attention.push({ label: "Publications waiting", value: data.publications_pending, href: "/app/activity" });
  if (data.reviews_failed > 0)
    attention.push({ label: "Failed reviews", value: data.reviews_failed, href: "/app/reviews" });
  if (data.publications_failed_or_superseded > 0)
    attention.push({
      label: "Failed or superseded publications",
      value: data.publications_failed_or_superseded,
      href: "/app/activity",
    });

  return (
    <>
      <PageHeader
        title="Overview"
        eyebrow="Workspace"
        description="Recent pull-request and review activity for your organization. Counts come from the backend."
        actions={
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-white/15 dark:text-zinc-200 dark:hover:bg-white/[0.04]"
          >
            Refresh
          </button>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="grid gap-6 lg:grid-cols-[1fr_280px]">
        <section aria-labelledby="recent-heading">
          <div className="mb-2 flex items-baseline justify-between">
            <h2 id="recent-heading" className="text-sm font-semibold tracking-tight">
              Recent pull requests
            </h2>
            <Link
              href="/app/pull-requests"
              className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400"
            >
              View all recent →
            </Link>
          </div>
          {data.recent_pull_requests.length === 0 ? (
            <EmptyState
              title="No pull requests yet"
              message="When GitHub sends pull-request events for your connected repositories, they will appear here. Connect GitHub in Settings to get started."
              action={
                <Link
                  href="/app/settings"
                  className="inline-block rounded-md bg-zinc-900 px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
                >
                  Open Settings
                </Link>
              }
            />
          ) : (
            <Panel>
              <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                {data.recent_pull_requests.map((pr) => (
                  <PullRequestRow key={pr.id} orgId={orgId} repoId={null} pr={pr} />
                ))}
              </ul>
            </Panel>
          )}
        </section>

        <aside className="space-y-6">
          {attention.length > 0 ? (
            <section aria-labelledby="attention-heading">
              <h2 id="attention-heading" className="mb-2 text-sm font-semibold tracking-tight">
                Needs attention
              </h2>
              <Panel className="px-2 py-2">
                {attention.map((item) => (
                  <CountLine key={item.label} label={item.label} value={item.value} href={item.href} />
                ))}
              </Panel>
            </section>
          ) : null}

          <section aria-labelledby="summary-heading">
            <h2 id="summary-heading" className="mb-2 text-sm font-semibold tracking-tight">
              Summary
            </h2>
            <Panel className="px-2 py-2">
              <CountLine label="Repositories" value={data.repositories} href="/app/repositories" />
              <CountLine label="Open pull requests" value={data.open_pull_requests} />
              <CountLine label="Reviews completed" value={data.reviews_completed} href="/app/reviews" />
              <CountLine label="Publications published" value={data.publications_published} href="/app/activity" />
              <CountLine label="GitHub installations" value={data.installations} href="/app/settings" />
            </Panel>
          </section>
        </aside>
      </div>
    </>
  );
}

export default function DashboardPage() {
  return <RequireAuth>{(orgId) => <Dashboard orgId={orgId} />}</RequireAuth>;
}
