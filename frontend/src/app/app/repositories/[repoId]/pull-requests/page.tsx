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
            href="/app/repositories"
            className="rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium transition hover:bg-zinc-100 dark:border-white/15 dark:hover:bg-white/[0.04]"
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
          className="w-full max-w-sm rounded-md border border-zinc-300 bg-white px-4 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 dark:border-white/15 dark:bg-ink-900"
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
              className={`rounded-md px-4 py-2 text-sm font-medium transition ${
                stateFilter === value
                  ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                  : "border border-zinc-300 dark:border-white/15"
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
            <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
              {query.data?.items.map((pr) => (
                <PullRequestRow key={pr.id} orgId={orgId} repoId={repoId} pr={pr} />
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
