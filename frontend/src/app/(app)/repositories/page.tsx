"use client";

import { useEffect, useState } from "react";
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
  StaleBanner,
  formatDateTime,
} from "@/components/ui";

const PAGE_SIZE = 25;

function RepositoriesPage({ orgId }: { orgId: string }) {
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(searchInput);
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const query = useQuery({
    queryKey: ["repositories", orgId, search, status, PAGE_SIZE, offset],
    queryFn: () =>
      api.repositories(orgId, {
        search: search || undefined,
        status: status || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const total = query.data?.total ?? 0;
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <>
      <PageHeader
        title="Repositories"
        description="Repositories connected through your GitHub App installations."
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="mb-5 flex flex-wrap gap-3">
        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search repositories…"
          aria-label="Search repositories"
          className="w-full max-w-sm rounded-full border border-neutral-300 bg-white px-4 py-2 text-sm outline-none focus:border-accent focus:ring-2 focus:ring-accent/30 dark:border-neutral-700 dark:bg-neutral-900"
        />
        <select
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
          aria-label="Filter by status"
          className="rounded-full border border-neutral-300 bg-white px-3 py-2 text-sm dark:border-neutral-700 dark:bg-neutral-900"
        >
          <option value="">All statuses</option>
          <option value="active">Active</option>
          <option value="archived">Archived</option>
          <option value="disabled">Disabled</option>
        </select>
      </div>

      {query.isPending ? (
        <LoadingState />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (query.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          title={search || status ? "No matching repositories" : "No repositories yet"}
          message={
            search || status
              ? "Try a different search term or status filter."
              : "Connect the GitHub App and select repositories. They will appear here after sync."
          }
        />
      ) : (
        <>
          <Card>
            <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
              {query.data?.items.map((repo) => (
                <li key={repo.id}>
                  <Link
                    href={`/repositories/${repo.id}/pull-requests`}
                    className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 transition hover:bg-neutral-50 dark:hover:bg-neutral-800/50"
                  >
                    <div className="min-w-0">
                      <p className="font-medium">
                        {repo.full_name}
                        <span className="ml-2 text-xs font-normal text-neutral-500 dark:text-neutral-400">
                          {repo.is_private ? "Private" : "Public"}
                        </span>
                      </p>
                      <p className="mt-0.5 text-sm text-neutral-500 dark:text-neutral-400">
                        default branch {repo.default_branch} · updated {formatDateTime(repo.updated_at)}
                      </p>
                    </div>
                    <div className="flex items-center gap-3 text-sm">
                      <span className="text-neutral-500 dark:text-neutral-400">
                        {repo.pull_request_count} pull request{repo.pull_request_count === 1 ? "" : "s"}
                      </span>
                      <span className="rounded-full bg-neutral-100 px-2.5 py-0.5 text-xs font-medium text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300">
                        {repo.status}
                      </span>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          </Card>
          <div className="mt-4 flex items-center justify-between text-sm text-neutral-500 dark:text-neutral-400">
            <span>
              Page {page} of {pages} · {total} total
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
  return <RequireAuth>{(orgId) => <RepositoriesPage orgId={orgId} />}</RequireAuth>;
}
