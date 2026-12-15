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
  StaleBanner,
  formatDateShort,
  shortSha,
} from "@/components/ui";

/**
 * Recent reviews, derived honestly from the overview endpoint: recent
 * pull requests that already have a latest review. No org-wide review
 * list endpoint exists in the backend, and none is invented here.
 */
function RecentReviews({ orgId }: { orgId: string }) {
  const query = useQuery({
    queryKey: ["overview", orgId],
    queryFn: () => api.overview(orgId),
  });

  if (query.isPending) return <LoadingState label="Loading recent reviews…" />;
  if (query.isError)
    return (
      <>
        <PageHeader title="AI Reviews" eyebrow="AI Reviews" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const reviewed = query.data.recent_pull_requests.filter((pr) => pr.latest_review_id);

  return (
    <>
      <PageHeader
        title="AI Reviews"
        eyebrow="AI Reviews"
        description="Recent pull requests with an AI review. Open a review for findings, evidence, suggested fixes, and publication state."
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />
      {reviewed.length === 0 ? (
        <EmptyState
          title="No reviews yet"
          message="When the backend completes an AI review for a pull request, it will appear here with a link to the full findings."
        />
      ) : (
        <Panel>
          <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
            {reviewed.map((pr) => (
              <li key={pr.id} className="px-4 py-3 transition hover:bg-zinc-50 dark:hover:bg-white/[0.02]">
                <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                  <div className="min-w-0 max-w-xl">
                    <Link
                      href={`/app/reviews/${pr.latest_review_id}`}
                      className="text-sm font-medium text-zinc-900 hover:text-blue-600 dark:text-zinc-50 dark:hover:text-blue-400"
                    >
                      {pr.title}
                    </Link>
                    <p className="mt-1 text-[13px] text-zinc-500 dark:text-zinc-400">
                      PR #{pr.github_pr_number}
                      {pr.author_login ? ` · ${pr.author_login}` : ""}
                      {" · "}
                      <span className="font-mono text-xs">{shortSha(pr.head_sha)}</span>
                      {" · updated "}
                      {formatDateShort(pr.updated_at)}
                    </p>
                  </div>
                  <div className="flex items-center gap-4">
                    <ReviewStatusBadge status={pr.review_status} />
                    <PublicationBadge status={pr.publication_status} />
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <RecentReviews orgId={orgId} />}</RequireAuth>;
}
