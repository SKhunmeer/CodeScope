"use client";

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

/**
 * Recent pull requests across the organization. The backend overview
 * endpoint returns the latest pull requests; no org-wide list endpoint
 * exists, and none is invented here.
 */
function RecentPrs({ orgId }: { orgId: string }) {
  const query = useQuery({
    queryKey: ["overview", orgId],
    queryFn: () => api.overview(orgId),
  });

  if (query.isPending) return <LoadingState label="Loading recent pull requests…" />;
  if (query.isError)
    return (
      <>
        <PageHeader title="Pull Requests" eyebrow="Workspace" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const prs = query.data.recent_pull_requests;
  const open = prs.filter((pr) => !pr.merged && !pr.draft);
  const draft = prs.filter((pr) => pr.draft && !pr.merged);
  const merged = prs.filter((pr) => pr.merged);
  const closed = prs.filter((pr) => !pr.merged && pr.state === "closed" && !pr.draft);
  const groups: { label: string; items: typeof prs }[] = [
    { label: "Open — needs review", items: open },
    { label: "Draft", items: draft },
    { label: "Closed", items: closed },
    { label: "Merged", items: merged },
  ].filter((g) => g.items.length > 0);

  return (
    <>
      <PageHeader
        title="Pull Requests"
        eyebrow="Workspace"
        description="Recent pull requests across your connected repositories, grouped by state. Open a repository for its full pull-request list."
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />
      {prs.length === 0 ? (
        <EmptyState
          title="No pull requests yet"
          message="Pull requests appear here after GitHub sends events for your connected repositories."
        />
      ) : (
        <div className="space-y-6">
          {groups.map((group) => (
            <section key={group.label} aria-label={group.label}>
              <div className="mb-2 flex items-baseline justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-[0.06em] text-zinc-500 dark:text-zinc-400">
                  {group.label}
                </h2>
                <span className="font-mono text-xs text-zinc-400 dark:text-zinc-500">{group.items.length}</span>
              </div>
              <Panel>
                <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                  {group.items.map((pr) => (
                    <PullRequestRow key={pr.id} orgId={orgId} repoId={null} pr={pr} />
                  ))}
                </ul>
              </Panel>
            </section>
          ))}
        </div>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <RecentPrs orgId={orgId} />}</RequireAuth>;
}
