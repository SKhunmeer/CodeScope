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

function Stat({ label, value, href, hint }: { label: string; value: number; href?: string; hint?: string }) {
  const body = (
    <>
      <p className="text-xs font-medium uppercase tracking-[0.06em] text-zinc-400 dark:text-zinc-500">{label}</p>
      <p className="mt-1.5 font-mono text-2xl font-semibold leading-none text-zinc-900 dark:text-zinc-50">{value}</p>
      {hint ? <p className="mt-1.5 text-xs text-zinc-400 dark:text-zinc-500">{hint}</p> : null}
    </>
  );
  return href ? (
    <Link href={href} className="block transition hover:border-zinc-300 dark:hover:border-white/20">
      <Panel className="px-4 py-4">{body}</Panel>
    </Link>
  ) : (
    <Panel className="px-4 py-4">{body}</Panel>
  );
}

function CountLine({ label, value, href }: { label: string; value: number; href?: string }) {
  const body = (
    <>
      <span className="text-zinc-600 dark:text-zinc-400">{label}</span>
      <span className="font-mono text-sm font-medium text-zinc-900 dark:text-zinc-50">{value}</span>
    </>
  );
  return href ? (
    <Link href={href} className="flex items-center justify-between rounded-md px-2 py-1.5 text-sm transition hover:bg-zinc-100 dark:hover:bg-white/[0.04]">
      {body}
    </Link>
  ) : (
    <div className="flex items-center justify-between px-2 py-1.5 text-sm">{body}</div>
  );
}

function Dashboard({ orgId }: { orgId: string }) {
  const query = useQuery({ queryKey: ["overview", orgId], queryFn: () => api.overview(orgId) });
  const repos = useQuery({
    queryKey: ["repositories", orgId, "", "", 5, 0],
    queryFn: () => api.repositories(orgId, { limit: 5, offset: 0 }),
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
  const pendingTotal = data.publications_pending + data.reviews_failed;

  const attention: { label: string; value: number; href: string }[] = [];
  if (data.publications_pending > 0)
    attention.push({ label: "Publications waiting", value: data.publications_pending, href: "/app/history" });
  if (data.reviews_failed > 0)
    attention.push({ label: "Failed reviews", value: data.reviews_failed, href: "/app/reviews" });
  if (data.publications_failed_or_superseded > 0)
    attention.push({ label: "Failed or superseded", value: data.publications_failed_or_superseded, href: "/app/history" });

  const repoItems = repos.data?.items ?? [];

  return (
    <>
      <PageHeader
        title="Overview"
        eyebrow="Workspace"
        description="Connected repositories, pull requests, and review activity for your organization. Every number comes from the backend."
        actions={
          <div className="flex gap-2">
            <Link href="/app/settings" className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-white/15 dark:text-zinc-200 dark:hover:bg-white/[0.04]">
              Connect GitHub
            </Link>
            <button type="button" onClick={() => { void query.refetch(); void repos.refetch(); }} className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-white/15 dark:text-zinc-200 dark:hover:bg-white/[0.04]">
              Refresh
            </button>
          </div>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Connected repositories" value={data.repositories} href="/app/repositories" hint="via GitHub App" />
        <Stat label="Open pull requests" value={data.open_pull_requests} href="/app/pull-requests" />
        <Stat label="Reviews completed" value={data.reviews_completed} href="/app/reviews" hint={`${data.reviews_failed} failed`} />
        <Stat label="Pending reviews" value={pendingTotal} href="/app/history" hint="waiting or failed" />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_300px]">
        <section aria-labelledby="recent-heading" className="min-w-0">
          <div className="mb-2 flex items-baseline justify-between">
            <h2 id="recent-heading" className="text-sm font-semibold tracking-tight">Recent pull requests</h2>
            <Link href="/app/pull-requests" className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400">View all recent →</Link>
          </div>
          {data.recent_pull_requests.length === 0 ? (
            <EmptyState
              title="No pull requests yet"
              message="When GitHub sends pull-request events for your connected repositories, they will appear here. Connect GitHub in Settings to get started."
              action={<Link href="/app/settings" className="inline-block rounded-md bg-zinc-900 px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white">Open Settings</Link>}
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

          <div className="mb-2 mt-6 flex items-baseline justify-between">
            <h2 className="text-sm font-semibold tracking-tight">Repository activity</h2>
            <Link href="/app/repositories" className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400">All repositories →</Link>
          </div>
          {repoItems.length === 0 ? (
            <EmptyState title="No repositories synced yet" message="After you install the GitHub App and select repositories, they appear here." />
          ) : (
            <Panel>
              <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                {repoItems.map((repo) => (
                  <li key={repo.id}>
                    <Link href={`/app/repositories/${repo.id}/pull-requests`} className="flex items-center justify-between gap-3 px-4 py-3 text-sm transition hover:bg-zinc-50 dark:hover:bg-white/[0.02]">
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-zinc-900 dark:text-zinc-50">{repo.full_name}</span>
                        <span className="block truncate text-xs text-zinc-400 dark:text-zinc-500">{repo.default_branch} · {repo.is_private ? "Private" : "Public"}</span>
                      </span>
                      <span className="shrink-0 font-mono text-xs text-zinc-500 dark:text-zinc-400">{repo.pull_request_count} PR{repo.pull_request_count === 1 ? "" : "s"}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
        </section>

        <aside className="space-y-6">
          {attention.length > 0 ? (
            <section aria-labelledby="attention-heading">
              <h2 id="attention-heading" className="mb-2 text-sm font-semibold tracking-tight">Needs attention</h2>
              <Panel className="px-2 py-2">
                {attention.map((item) => (<CountLine key={item.label} label={item.label} value={item.value} href={item.href} />))}
              </Panel>
            </section>
          ) : null}
          <section aria-labelledby="quick-heading">
            <h2 id="quick-heading" className="mb-2 text-sm font-semibold tracking-tight">Quick actions</h2>
            <Panel className="px-2 py-2">
              <CountLine label="Review pull requests" value={data.open_pull_requests} href="/app/pull-requests" />
              <CountLine label="Open AI reviews" value={data.reviews_completed} href="/app/reviews" />
              <CountLine label="Publication history" value={data.publications_published} href="/app/history" />
              <CountLine label="Analytics" value={data.reviews_completed + data.reviews_failed} href="/app/analytics" />
            </Panel>
          </section>
          <section aria-labelledby="summary-heading">
            <h2 id="summary-heading" className="mb-2 text-sm font-semibold tracking-tight">Summary</h2>
            <Panel className="px-2 py-2">
              <CountLine label="GitHub installations" value={data.installations} href="/app/settings" />
              <CountLine label="Publications published" value={data.publications_published} href="/app/history" />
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
