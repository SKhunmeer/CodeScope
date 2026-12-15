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
  Panel,
  PublicationBadge,
  ReviewStatusBadge,
  StaleBanner,
  formatDateTime,
  shortSha,
} from "@/components/ui";

function MetaCell({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="px-4 py-3.5">
      <dt className="text-[11px] font-medium uppercase tracking-[0.08em] text-zinc-500 dark:text-zinc-400">
        {label}
      </dt>
      <dd className={`mt-1 truncate text-sm font-medium ${mono ? "font-mono" : ""}`}>{value}</dd>
    </div>
  );
}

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
  const stateLabel = pr.merged ? "Merged" : pr.state;
  const currentReview = reviews.find((r) => r.is_current_head) ?? reviews[0];

  return (
    <>
      <PageHeader
        eyebrow="Pull requests"
        title={`#${pr.github_pr_number} ${pr.title}`}
        description={repository_full_name ?? undefined}
        actions={
          pr.html_url ? (
            <a
              href={pr.html_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
            >
              View on GitHub
            </a>
          ) : undefined
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      {/* Facts band */}
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-zinc-200 bg-zinc-200 dark:border-white/10 dark:bg-white/[0.06] sm:grid-cols-3 xl:grid-cols-6">
        {[
          <MetaCell key="s" label="State" value={`${stateLabel}${pr.draft ? " · draft" : ""}`} />,
          <MetaCell key="a" label="Author" value={pr.author_login ?? "—"} />,
          <MetaCell key="b" label="Branches" value={`${pr.head_branch} → ${pr.base_branch}`} />,
          <MetaCell key="h" label="Head commit" value={shortSha(pr.head_sha)} mono />,
          <MetaCell
            key="f"
            label="Files stored"
            value={`${pr.changed_files_stored}${pr.files_expected_total != null ? ` / ${pr.files_expected_total}` : ""}`}
          />,
          <MetaCell key="y" label="File sync" value={pr.files_sync_state} />,
        ].map((cell, i) => (
          <div key={i} className="bg-white dark:bg-ink-900">
            {cell}
          </div>
        ))}
      </dl>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {currentReview ? (
            <section aria-labelledby="latest-review-heading">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 id="latest-review-heading" className="text-base font-semibold tracking-tight">
                  Latest AI review
                </h2>
                <Link
                  href={`/app/reviews/${currentReview.id}`}
                  className="text-sm font-medium text-blue-600 hover:underline dark:text-blue-400"
                >
                  Open full review →
                </Link>
              </div>
              <Card className="px-5 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <p className="font-medium">
                      Review of commit{" "}
                      <span className="font-mono">{shortSha(currentReview.reviewed_commit_sha)}</span>
                      {currentReview.is_current_head ? (
                        <span className="ml-2 rounded bg-blue-50 px-1.5 py-0.5 text-xs font-medium text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">
                          current head
                        </span>
                      ) : null}
                    </p>
                    <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                      {currentReview.provider_name} · {currentReview.model_name} ·{" "}
                      {currentReview.finding_count} findings · {currentReview.files_reviewed} reviewed /{" "}
                      {currentReview.files_skipped} skipped
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <ReviewStatusBadge status={currentReview.status} />
                    <PublicationBadge status={currentReview.publication_status} />
                  </div>
                </div>
                <p className="mt-2 text-xs text-zinc-400 dark:text-zinc-500">
                  Reviewed {formatDateTime(currentReview.reviewed_at)}
                </p>
              </Card>
            </section>
          ) : null}

          <section aria-labelledby="reviews-heading">
            <h2 id="reviews-heading" className="mb-3 text-base font-semibold tracking-tight">
              All AI reviews ({reviews.length})
            </h2>
            {reviews.length === 0 ? (
              <EmptyState
                title="No AI review yet"
                message="Reviews are created by the backend when a pull request event is processed and the AI engine is enabled."
              />
            ) : (
              <Card>
                <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                  {reviews.map((review) => (
                    <li key={review.id} className="px-5 py-4">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div>
                          <Link
                            href={`/app/reviews/${review.id}`}
                            className="font-medium hover:text-blue-600 dark:text-blue-400"
                          >
                            Review of commit {shortSha(review.reviewed_commit_sha)}
                            {review.is_current_head ? " (current head)" : ""}
                          </Link>
                          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                            {review.provider_name} · {review.model_name} · {review.finding_count}{" "}
                            findings · {review.files_reviewed} reviewed / {review.files_skipped} skipped
                          </p>
                          <p className="mt-0.5 text-xs text-zinc-400">{formatDateTime(review.reviewed_at)}</p>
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

          {pr.body ? (
            <section aria-labelledby="desc-heading">
              <h2 id="desc-heading" className="mb-3 text-base font-semibold tracking-tight">
                Description
              </h2>
              <Panel className="px-5 py-4">
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-600 dark:text-zinc-300">
                  {pr.body}
                </p>
              </Panel>
            </section>
          ) : null}
        </div>

        <aside className="space-y-6">
          <Card className="px-5 py-5">
            <h2 className="text-base font-semibold tracking-tight">Status</h2>
            <div className="mt-3 flex flex-col gap-2.5">
              <div className="flex items-center justify-between">
                <span className="text-sm text-zinc-500 dark:text-zinc-400">AI review</span>
                <ReviewStatusBadge status={pr.review_status} />
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm text-zinc-500 dark:text-zinc-400">GitHub publication</span>
                <PublicationBadge status={pr.publication_status} />
              </div>
            </div>
            <p className="mt-4 border-t border-zinc-100 pt-3 text-xs leading-relaxed text-zinc-400 dark:border-white/[0.06]">
              Publication state comes from the backend publication row. CodeScope never marks a
              review published before GitHub confirms it.
            </p>
          </Card>

          <Card className="px-5 py-5">
            <h2 className="text-base font-semibold tracking-tight">Pull request</h2>
            <dl className="mt-3 space-y-2.5 text-sm">
              <div className="flex justify-between gap-3">
                <dt className="text-zinc-500 dark:text-zinc-400">Repository</dt>
                <dd className="font-medium">{repository_full_name ?? "—"}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-zinc-500 dark:text-zinc-400">Author</dt>
                <dd className="font-medium">{pr.author_login ?? "—"}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-zinc-500 dark:text-zinc-400">Last updated</dt>
                <dd className="font-medium">{formatDateTime(pr.updated_at)}</dd>
              </div>
            </dl>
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
      {(orgId) =>
        prId ? (
          <PrDetail orgId={orgId} prId={prId} />
        ) : (
          <LoadingState label="Loading..." />
        )}
    </RequireAuth>
  );
}
