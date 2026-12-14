"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  PublicationBadge,
  ReviewStatusBadge,
  StaleBanner,
  formatDateTime,
  shortSha,
} from "@/components/ui";

function PrDetail({ orgId, prId }: { orgId: string; prId: string }) {
  const query = useQuery({
    queryKey: ["pr", orgId, prId],
    queryFn: () => api.pullRequest(orgId, prId),
  });

  if (query.isPending) return <LoadingState label="Loading pull request…" />;
  if (query.isError)
    return (
      <>
        <PageHeader title="Pull request" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );

  const { pull_request: pr, repository_full_name, reviews } = query.data;

  return (
    <>
      <PageHeader
        title={`#${pr.github_pr_number} ${pr.title}`}
        description={repository_full_name ?? undefined}
        actions={
          pr.html_url ? (
            <a
              href={pr.html_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-full bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-neutral-700 dark:bg-white dark:text-neutral-900 dark:hover:bg-neutral-200"
            >
              View on GitHub
            </a>
          ) : undefined
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card className="px-5 py-5">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-4 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">State</dt>
                <dd className="mt-0.5 font-medium">
                  {pr.merged ? "Merged" : pr.state}
                  {pr.draft ? " · draft" : ""}
                </dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Author</dt>
                <dd className="mt-0.5 font-medium">{pr.author_login ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Branches</dt>
                <dd className="mt-0.5 font-medium">
                  {pr.head_branch} → {pr.base_branch}
                </dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Head commit</dt>
                <dd className="mt-0.5 font-mono font-medium">{shortSha(pr.head_sha)}</dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">Changed files stored</dt>
                <dd className="mt-0.5 font-medium">
                  {pr.changed_files_stored}
                  {pr.files_expected_total != null ? ` / ${pr.files_expected_total}` : ""}
                </dd>
              </div>
              <div>
                <dt className="text-neutral-500 dark:text-neutral-400">File sync</dt>
                <dd className="mt-0.5 font-medium">{pr.files_sync_state}</dd>
              </div>
            </dl>
            <p className="mt-4 text-xs text-neutral-400">Last updated {formatDateTime(pr.updated_at)}</p>
            {pr.body ? (
              <div className="mt-5">
                <h3 className="text-sm font-medium text-neutral-700 dark:text-neutral-200">Description</h3>
                <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-neutral-600 dark:text-neutral-300">
                  {pr.body}
                </p>
              </div>
            ) : null}
          </Card>

          <section>
            <h2 className="mb-3 text-base font-semibold">AI reviews ({reviews.length})</h2>
            {reviews.length === 0 ? (
              <EmptyState
                title="No AI review yet"
                message="Reviews are created by the backend when a pull request event is processed and the AI engine is enabled."
              />
            ) : (
              <Card>
                <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
                  {reviews.map((review) => (
                    <li key={review.id} className="px-5 py-4">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div>
                          <Link
                            href={`/reviews/${review.id}`}
                            className="font-medium hover:text-accent"
                          >
                            Review of commit {shortSha(review.reviewed_commit_sha)}
                            {review.is_current_head ? " (current head)" : ""}
                          </Link>
                          <p className="mt-1 text-sm text-neutral-500 dark:text-neutral-400">
                            {review.provider_name} · {review.model_name} · {review.finding_count}{" "}
                            findings · {review.files_reviewed} reviewed / {review.files_skipped} skipped
                          </p>
                          <p className="mt-0.5 text-xs text-neutral-400">
                            {formatDateTime(review.reviewed_at)}
                          </p>
                        </div>
                        <div className="flex gap-2">
                          <ReviewStatusBadge status={review.status} />
                          <PublicationBadge status={review.publication_status} />
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
          </section>
        </div>

        <aside>
          <Card className="px-5 py-5">
            <h2 className="text-base font-semibold">Latest status</h2>
            <div className="mt-3 flex flex-col gap-2">
              <ReviewStatusBadge status={pr.review_status} />
              <PublicationBadge status={pr.publication_status} />
            </div>
            <p className="mt-4 text-xs leading-relaxed text-neutral-400">
              Publication state comes from the backend publication row. CodeScope never marks a
              review published before GitHub confirms it.
            </p>
          </Card>
        </aside>
      </div>
    </>
  );
}

export default function Page() {
  const params = useParams<{ prId: string }>();
  const prId = params.prId;
  return (
    <RequireAuth>
      {(orgId) => (prId ? <PrDetail orgId={orgId} prId={prId} /> : <LoadingState label="Loading…" />)}
    </RequireAuth>
  );
}
