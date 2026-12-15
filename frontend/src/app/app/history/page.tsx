"use client";

import { useState } from "react";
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
  PublicationBadge,
  StaleBanner,
  formatDateTime,
  shortSha,
} from "@/components/ui";

const PAGE_SIZE = 25;
const STATUSES = [
  "",
  "pending",
  "publishing",
  "partially_published",
  "published",
  "reconciling",
  "retry",
  "failed",
  "superseded",
] as const;

function PublicationsPage({ orgId }: { orgId: string }) {
  const [status, setStatus] = useState<string>("");
  const [offset, setOffset] = useState(0);

  const query = useQuery({
    queryKey: ["publications", orgId, status, PAGE_SIZE, offset],
    queryFn: () =>
      api.publications(orgId, {
        status: status || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const total = query.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <>
      <PageHeader
        title="Review History"
        description="Every AI review and its GitHub publication attempt, with confirmed state."
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="mb-5 flex flex-wrap gap-2" role="tablist" aria-label="Filter by publication status">
        {STATUSES.map((value) => (
          <button
            key={value || "all"}
            type="button"
            role="tab"
            aria-selected={status === value}
            onClick={() => {
              setStatus(value);
              setOffset(0);
            }}
            className={`rounded-md px-3.5 py-1.5 text-sm font-medium transition ${
              status === value
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                : "border border-zinc-300 hover:bg-zinc-100 dark:border-white/15 dark:hover:bg-white/[0.04]"
            }`}
          >
            {value === "" ? "All" : value.replace(/_/g, " ")}
          </button>
        ))}
      </div>

      {query.isPending ? (
        <LoadingState label="Loading publications…" />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (query.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          title="No review history yet"
          message={
            status
              ? "No publications have this status."
              : "When an AI review is created, its GitHub publication attempt will appear here."
          }
        />
      ) : (
        <>
          <Card>
            <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
              {query.data?.items.map((pub) => (
                <li key={pub.id} className="px-5 py-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="font-medium">
                        {pub.repository_full_name ?? "Repository"} · PR #{pub.pr_number ?? "?"}
                      </p>
                      <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                        commit <span className="font-mono">{shortSha(pub.reviewed_commit_sha)}</span>
                        {" · attempts "}
                        {pub.attempt_count}
                        {pub.published_at ? ` · published ${formatDateTime(pub.published_at)}` : ""}
                        {pub.next_retry_at ? ` · next retry ${formatDateTime(pub.next_retry_at)}` : ""}
                      </p>
                      {pub.failure_reason ? (
                        <p className="mt-1 text-sm text-red-600 dark:text-red-400">
                          {pub.failure_reason}
                        </p>
                      ) : null}
                      {pub.github_review_url ? (
                        <p className="mt-2 text-sm">
                          <a
                            href={pub.github_review_url}
                            target="_blank"
                            rel="noreferrer"
                            className="font-medium text-blue-600 hover:underline dark:text-blue-400"
                          >
                            View GitHub review →
                          </a>
                        </p>
                      ) : null}
                    </div>
                    <div className="flex flex-col items-end gap-2">
                      <PublicationBadge status={pub.status} />
                      <Link
                        href={`/app/reviews/${pub.review_id}`}
                        className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400"
                      >
                        Open review
                      </Link>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
          <div className="mt-4 flex items-center justify-between text-sm text-zinc-500 dark:text-zinc-400">
            <span>
              {total} total · page {Math.floor(offset / PAGE_SIZE) + 1} of {pages}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-md border border-zinc-300 px-3 py-1.5 disabled:opacity-40 dark:border-white/15"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-md border border-zinc-300 px-3 py-1.5 disabled:opacity-40 dark:border-white/15"
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <PublicationsPage orgId={orgId} />}</RequireAuth>;
}
