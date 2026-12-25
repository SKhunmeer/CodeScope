"use client";

import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import { RequireAuth } from "@/components/Protected";
import {
  EmptyState,
  ErrorState,
  IndexStatusBadge,
  LoadingState,
  PageHeader,
  Panel,
  StaleBanner,
} from "@/components/ui";

function GitHubPage({ orgId }: { orgId: string }) {
  const installs = useQuery({
    queryKey: ["installations", orgId],
    queryFn: () => api.installations(orgId),
  });
  const repos = useQuery({
    queryKey: ["repositories", orgId, "", "active", 100, 0],
    queryFn: () => api.repositories(orgId, { status: "active", limit: 100, offset: 0 }),
  });

  const loading = installs.isPending || repos.isPending;
  const error = installs.error ?? repos.error;
  const activeInstalls = (installs.data?.items ?? []).filter((i) => i.status === "active").length;

  const [installId, setInstallId] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [indexingRepoId, setIndexingRepoId] = useState<string | null>(null);
  const [indexError, setIndexError] = useState<string | null>(null);
  const [indexNotice, setIndexNotice] = useState<string | null>(null);

  async function onConnect(event: FormEvent) {
    event.preventDefault();
    setActionError(null);
    setActionNotice(null);
    const id = Number(installId.trim());
    if (!Number.isInteger(id) || id <= 0) {
      setActionError("Enter a positive GitHub installation ID.");
      return;
    }
    setConnecting(true);
    try {
      const row = await api.associateInstallation(orgId, id);
      setInstallId("");
      setActionNotice(`Connected installation #${row.github_installation_id} (${row.account_login}). Now sync its repositories.`);
      await installs.refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Connecting the installation failed. Please try again.");
    } finally {
      setConnecting(false);
    }
  }

  async function onSync(installationRowId: string) {
    setActionError(null);
    setActionNotice(null);
    setBusyId(installationRowId);
    try {
      const report = await api.syncInstallation(orgId, installationRowId);
      setActionNotice(
        `Sync complete: ${report.created} created, ${report.updated} updated, ${report.unchanged} unchanged, ${report.deactivated} deactivated.`,
      );
      await installs.refetch();
      await repos.refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Repository sync failed. Please try again.");
    } finally {
      setBusyId(null);
    }
  }

  async function onIndex(repoId: string, fullName: string) {
    setIndexError(null);
    setIndexNotice(null);
    setIndexingRepoId(repoId);
    try {
      const result = await api.triggerRepositoryIndex(orgId, repoId);
      setIndexNotice(`Index requested for ${fullName} (status: ${result.status ?? "queued"}).`);
      await repos.refetch();
    } catch (err) {
      setIndexError(err instanceof ApiError ? err.message : "Indexing request failed. Please try again.");
    } finally {
      setIndexingRepoId(null);
    }
  }

  const indexBusy = (status: string | null) => status === "queued" || status === "indexing";

  return (
    <>
      <PageHeader
        title="Settings"
        eyebrow="Workspace"
        description="GitHub App connection for your organization. No installation credentials are ever shown here."
      />
      <StaleBanner
        isStale={installs.isStale || repos.isStale}
        onRefresh={() => {
          void installs.refetch();
          void repos.refetch();
        }}
      />
      {loading ? (
        <LoadingState />
      ) : error ? (
        <ErrorState
          error={error}
          onRetry={() => {
            void installs.refetch();
            void repos.refetch();
          }}
        />
      ) : (
        <>
          <section
            aria-label="Connection summary"
            className="mb-8 grid gap-px overflow-hidden rounded-xl border border-zinc-200 bg-zinc-200 dark:border-white/10 dark:bg-white/[0.06] sm:grid-cols-3"
          >
            <div className="bg-white px-5 py-4 dark:bg-ink-900">
              <p className="text-xs font-medium uppercase tracking-[0.08em] text-zinc-500 dark:text-zinc-400">
                Installations
              </p>
              <p className="mt-1 text-2xl font-semibold tracking-tight">
                {installs.data?.items.length ?? 0}
                <span className="ml-2 text-sm font-normal text-zinc-400">
                  {activeInstalls} active
                </span>
              </p>
            </div>
            <div className="bg-white px-5 py-4 dark:bg-ink-900">
              <p className="text-xs font-medium uppercase tracking-[0.08em] text-zinc-500 dark:text-zinc-400">
                Active repositories
              </p>
              <p className="mt-1 text-2xl font-semibold tracking-tight">{repos.data?.total ?? 0}</p>
            </div>
            <div className="bg-white px-5 py-4 dark:bg-ink-900">
              <p className="text-xs font-medium uppercase tracking-[0.08em] text-zinc-500 dark:text-zinc-400">
                Pull requests synced
              </p>
              <p className="mt-1 text-2xl font-semibold tracking-tight">
                {(repos.data?.items ?? []).reduce((sum, r) => sum + r.pull_request_count, 0)}
              </p>
            </div>
          </section>

          <div className="grid items-start gap-8 lg:grid-cols-[1fr_1.4fr]">
            <section aria-labelledby="install-heading">
              <h2 id="install-heading" className="mb-2 text-sm font-semibold tracking-tight">
                GitHub App installations
              </h2>
              <p className="mb-3 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                The account that granted CodeScope access. Install or remove the app on GitHub.
                Already installed it? Enter the installation ID from the GitHub app settings URL
                (github.com/settings/installations/&lt;ID&gt;) to connect it here. Only organization
                owners and admins can connect installations.
              </p>
              <form onSubmit={onConnect} className="mb-4 flex gap-2">
                <label htmlFor="install-id" className="sr-only">GitHub installation ID</label>
                <input
                  id="install-id"
                  inputMode="numeric"
                  value={installId}
                  onChange={(e) => setInstallId(e.target.value)}
                  placeholder="GitHub installation ID"
                  className="w-full min-w-0 rounded-md border border-zinc-200 bg-white px-3 py-2 text-sm text-zinc-900 outline-none transition placeholder:text-zinc-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-100"
                />
                <button
                  type="submit"
                  disabled={connecting}
                  className="shrink-0 rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
                >
                  {connecting ? "Connecting…" : "Connect"}
                </button>
              </form>
              {actionError ? (
                <p role="alert" className="mb-4 text-sm font-medium text-red-600 dark:text-red-400">{actionError}</p>
              ) : null}
              {actionNotice ? (
                <p role="status" className="mb-4 text-sm text-emerald-700 dark:text-emerald-400">{actionNotice}</p>
              ) : null}
              {(installs.data?.items.length ?? 0) === 0 ? (
                <EmptyState
                  title="No GitHub App installation yet"
                  message="Install the CodeScope GitHub App on your organization or personal account. Repositories you select there will appear in CodeScope automatically after the installation webhook is processed."
                />
              ) : (
                <Panel>
                  <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                    {installs.data?.items.map((inst) => (
                      <li key={inst.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                        <div>
                          <p className="text-sm font-medium text-zinc-900 dark:text-zinc-50">
                            {inst.account_login}
                            <span className="ml-2 text-xs font-normal text-zinc-400 dark:text-zinc-500">
                              {inst.account_type}
                            </span>
                          </p>
                          <p className="mt-0.5 font-mono text-xs text-zinc-400 dark:text-zinc-500">
                            installation #{inst.github_installation_id}
                          </p>
                        </div>
                        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-600 dark:text-zinc-300">
                          <span
                            aria-hidden
                            className={`h-1.5 w-1.5 rounded-full ${
                              inst.status === "active" ? "bg-emerald-500" : "bg-red-500"
                            }`}
                          />
                          {inst.status}
                        </span>
                        <button
                          type="button"
                          disabled={busyId === inst.id || inst.status !== "active"}
                          onClick={() => void onSync(inst.id)}
                          className="rounded-md border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-50 disabled:opacity-50 dark:border-white/10 dark:text-zinc-200 dark:hover:bg-white/[0.04]"
                        >
                          {busyId === inst.id ? "Syncing…" : "Sync repositories"}
                        </button>
                      </li>
                    ))}
                  </ul>
                </Panel>
              )}
            </section>

            <section aria-labelledby="repos-heading">
              <h2 id="repos-heading" className="mb-2 text-sm font-semibold tracking-tight">
                Repositories available to you
              </h2>
              <p className="mb-3 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                Active repositories synced from your installations. Open Repositories to browse
                pull requests per repository. Index a repository to store its code chunks for AI
                review context and semantic search. Indexing runs in the background worker; this
                page shows the last known status.
              </p>
              {indexError ? (
                <p role="alert" className="mb-4 text-sm font-medium text-red-600 dark:text-red-400">{indexError}</p>
              ) : null}
              {indexNotice ? (
                <p role="status" className="mb-4 text-sm text-emerald-700 dark:text-emerald-400">{indexNotice}</p>
              ) : null}
              {(repos.data?.items.length ?? 0) === 0 ? (
                <EmptyState
                  title="No repositories synced yet"
                  message="After installing the GitHub App and selecting repositories, they are synced into CodeScope by the backend worker."
                />
              ) : (
                <Panel>
                  <ul className="grid divide-y divide-zinc-100 dark:divide-white/[0.06] sm:grid-cols-2 sm:divide-y-0">
                    {repos.data?.items.map((repo) => (
                      <li
                        key={repo.id}
                        className="flex flex-wrap items-center justify-between gap-3 border-zinc-100 px-4 py-3 dark:border-white/[0.06] sm:border-b"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-zinc-900 dark:text-zinc-50">
                            {repo.full_name}
                          </p>
                          <p className="text-xs text-zinc-400 dark:text-zinc-500">
                            {repo.is_private ? "Private" : "Public"} · {repo.pull_request_count} PR
                            {repo.pull_request_count === 1 ? "" : "s"}
                            {repo.index_status === "ready"
                              ? ` · ${repo.index_chunk_count} code chunks`
                              : ""}
                          </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          <IndexStatusBadge status={repo.index_status} />
                          <button
                            type="button"
                            disabled={indexingRepoId === repo.id || indexBusy(repo.index_status)}
                            onClick={() => void onIndex(repo.id, repo.full_name)}
                            aria-label={`Index code for ${repo.full_name}`}
                            className="rounded-md border border-zinc-200 px-2.5 py-1 text-xs font-medium text-zinc-700 transition hover:bg-zinc-50 disabled:opacity-50 dark:border-white/10 dark:text-zinc-200 dark:hover:bg-white/[0.04]"
                          >
                            {indexingRepoId === repo.id
                              ? "Requesting…"
                              : indexBusy(repo.index_status)
                                ? "In progress"
                                : "Index code"}
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </Panel>
              )}
              <p className="mt-3 text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
                Showing {repos.data?.items.length ?? 0} of {repos.data?.total ?? 0} active repositories.
                Repository sync runs on the backend when you press Sync repositories, and again automatically
                when GitHub reports installation repository changes.
              </p>
            </section>
          </div>
        </>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <GitHubPage orgId={orgId} />}</RequireAuth>;
}
