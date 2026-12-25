"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  EmptyState,
  ErrorState,
  IndexStatusBadge,
  LoadingState,
  PageHeader,
  StaleBanner,
  relativeTime,
} from "@/components/ui";
import { I } from "@/components/icons";

const PAGE_SIZE = 24;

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
        eyebrow="Workspace"
        description="Repositories connected through your GitHub App installations. Open one to see its pull requests."
        actions={
          <span className="rounded-md border border-zinc-200 px-2.5 py-1 text-xs font-medium text-zinc-600 dark:border-white/10 dark:text-zinc-300">
            {total} connected
          </span>
        }
      />
      <StaleBanner isStale={query.isStale} onRefresh={() => void query.refetch()} />

      <div className="mb-5 flex flex-wrap gap-3">
        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search repositories…"
          aria-label="Search repositories"
          className="w-full max-w-sm rounded-md border border-zinc-300 bg-white px-4 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 dark:border-white/15 dark:bg-ink-900"
        />
        <select
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
          aria-label="Filter by status"
          className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-white/15 dark:bg-ink-900"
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
          <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {query.data?.items.map((repo) => (
              <li key={repo.id}>
                <Link
                  href={`/app/repositories/${repo.id}/pull-requests`}
                  className="group flex h-full flex-col rounded-xl border border-zinc-200 bg-white p-5 transition hover:border-zinc-300 hover:shadow-sm dark:border-white/10 dark:bg-ink-900 dark:hover:border-white/20"
                >
                  <div className="flex items-start justify-between gap-3">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-zinc-100 text-zinc-600 dark:bg-white/[0.06] dark:text-zinc-300">
                      <I.repo className="h-[18px] w-[18px]" />
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-600 dark:text-zinc-300">
                      <span
                        aria-hidden
                        className={`h-1.5 w-1.5 rounded-full ${
                          repo.status === "active"
                            ? "bg-emerald-500"
                            : repo.status === "archived"
                              ? "bg-zinc-400"
                              : "bg-red-500"
                        }`}
                      />
                      {repo.status}
                    </span>
                  </div>

                  <p className="mt-3.5 truncate text-sm font-semibold tracking-tight text-zinc-900 group-hover:underline dark:text-zinc-50">
                    {repo.full_name}
                  </p>
                  <p className="mt-1 truncate font-mono text-xs text-zinc-500 dark:text-zinc-400">
                    {repo.default_branch} · {repo.is_private ? "Private" : "Public"} · updated{" "}
                    {relativeTime(repo.updated_at)}
                  </p>
                  <div className="mt-2 flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
                    <span className="text-zinc-400 dark:text-zinc-500">Code index</span>
                    <IndexStatusBadge status={repo.index_status} />
                    {repo.index_status === "ready" ? (
                      <span className="text-zinc-400 dark:text-zinc-500">
                        · {repo.index_chunk_count} chunks
                      </span>
                    ) : null}
                  </div>

                  <div className="mt-4 flex items-center justify-between border-t border-zinc-100 pt-3.5 text-xs dark:border-white/[0.06]">
                    <span className="font-medium text-zinc-700 dark:text-zinc-200">
                      {repo.pull_request_count} pull request{repo.pull_request_count === 1 ? "" : "s"}
                    </span>
                    <span className="text-zinc-400 transition group-hover:text-blue-600 dark:text-zinc-500 dark:group-hover:text-blue-400">
                      View pull requests →
                    </span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          <div className="mt-5 flex items-center justify-between text-sm text-zinc-500 dark:text-zinc-400">
            <span>
              Page {page} of {pages} · {total} total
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
  return <RequireAuth>{(orgId) => <RepositoriesPage orgId={orgId} />}</RequireAuth>;
}
