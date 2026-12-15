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

  return (
    <>
      <PageHeader
        title="Pull Requests"
        eyebrow="Workspace"
        description="The most recent pull requests across your connected repositories, newest first. Open a repository for its full pull-request list."
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />
      {prs.length === 0 ? (
        <EmptyState
          title="No pull requests yet"
          message="Pull requests appear here after GitHub sends events for your connected repositories."
        />
      ) : (
        <Panel>
          <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
            {prs.map((pr) => (
              <PullRequestRow key={pr.id} orgId={orgId} repoId={null} pr={pr} />
            ))}
          </ul>
        </Panel>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <RecentPrs orgId={orgId} />}</RequireAuth>;
}
