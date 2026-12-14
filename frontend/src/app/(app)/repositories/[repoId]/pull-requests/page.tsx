"use client";

import { useEffect, useState } from "react";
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
  StaleBanner,
} from "@/components/ui";
import { PullRequestRow } from "@/features/pull-requests/PullRequestRow";

const PAGE_SIZE = 25;

function RepoPrs({ orgId, repoId }: { orgId: string; repoId: string }) {
  const [stateFilter, setStateFilter] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(searchInput);
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const query = useQuery({
    queryKey: ["repo-prs", orgId, repoId, stateFilter, search, PAGE_SIZE, offset],
    queryFn: () =>
      api.repositoryPullRequests(orgId, repoId, {
        state: stateFilter || undefined,
        search: search || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const total = query.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <>
      <PageHeader
        title={query.data?.repository.full_name ?? "Pull requests"}
        description="Pull requests with their latest AI review and publication status."
        actions={
          <Link
            href="/repositories"
            className="rounded-full border border-neutral-300 px-4 py-2 text-sm font-medium transition hover:bg-neutral-100 dark:border-neutral-700 dark:hover:bg-neutral-800"
          >
            ← All repositories
          </Link>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="mb-5 flex flex-wrap gap-3">
        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search by title…"
          aria-label="Search pull requests by title"
          className="w-full max-w-sm rounded-full border border-neutral-300 bg-white px-4 py-2 text-sm outline-none focus:border-accent focus:ring-2 focus:ring-accent/30 dark:border-neutral-700 dark:bg-neutral-900"
        />
        <div className="flex gap-2" role="tablist" aria-label="Filter by state">
          {[
            ["", "All"],
            ["open", "Open"],
            ["closed", "Closed"],
          ].map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={stateFilter === value}
              onClick={() => {
                setStateFilter(value);
                setOffset(0);
              }}
              className={`rounded-full px-4 py-2 text-sm font-medium transition ${
                stateFilter === value
                  ? "bg-neutral-900 text-white dark:bg-white dark:text-neutral-900"
                  : "border border-neutral-300 dark:border-neutral-700"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {query.isPending ? (
        <LoadingState />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (query.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          title="No pull requests found"
          message={
            stateFilter || search
              ? "No pull requests match this filter yet."
              : "Pull requests appear here after GitHub sends events for this repository."
          }
        />
      ) : (
        <>
          <Card>
            <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
              {query.data?.items.map((pr) => (
                <PullRequestRow key={pr.id} orgId={orgId} repoId={repoId} pr={pr} />
              ))}
            </ul>
          </Card>
          <div className="mt-4 flex items-center justify-between text-sm text-neutral-500 dark:text-neutral-400">
            <span>
              {total} total · page {Math.floor(offset / PAGE_SIZE) + 1} of {pages}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-full border border-neutral-300 px-3 py-1.5 disabled:opacity-40 dark:border-neutral-700"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-full border border-neutral-300 px-3 py-1.5 disabled:opacity-40 dark:border-neutral-700"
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
  const params = useParams<{ repoId: string }>();
  const repoId = params.repoId;
  return (
    <RequireAuth>
      {(orgId) =>
        repoId ? <RepoPrs orgId={orgId} repoId={repoId} /> : <LoadingState label="Loading repository…" />
      }
    </RequireAuth>
  );
}
