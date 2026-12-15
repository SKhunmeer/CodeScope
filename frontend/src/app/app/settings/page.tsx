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
        <div className="space-y-8">
          <section aria-labelledby="install-heading">
            <h2 id="install-heading" className="mb-2 text-sm font-semibold tracking-tight">
              GitHub App installations
            </h2>
            {(installs.data?.items.length ?? 0) === 0 ? (
              <EmptyState
                title="No GitHub App installation yet"
                message="Install the CodeScope GitHub App on your organization or personal account. Repositories you select there will appear in CodeScope automatically after the installation webhook is processed."
              />
            ) : (
              <Panel>
                <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                  {installs.data?.items.map((inst) => (
                    <li key={inst.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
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
            {(repos.data?.items.length ?? 0) === 0 ? (
              <EmptyState
                title="No repositories synced yet"
                message="After installing the GitHub App and selecting repositories, they are synced into CodeScope by the backend worker."
              />
            ) : (
              <Panel>
                <ul className="divide-y divide-zinc-100 dark:divide-white/[0.06]">
                  {repos.data?.items.map((repo) => (
                    <li key={repo.id} className="flex items-center justify-between gap-3 px-4 py-3">
                      <span className="text-sm font-medium text-zinc-900 dark:text-zinc-50">
                        {repo.full_name}
                      </span>
                      <span className="text-xs text-zinc-400 dark:text-zinc-500">
                        {repo.is_private ? "Private" : "Public"} · {repo.pull_request_count} PR
                        {repo.pull_request_count === 1 ? "" : "s"}
                      </span>
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
            <p className="mt-3 text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
              Showing {repos.data?.items.length ?? 0} of {repos.data?.total ?? 0} active repositories.
              Installation and sync happen on GitHub and in the backend worker; this page only reads
              confirmed state.
            </p>
          </section>
        </div>
      )}
    </>
  );
}

export default function Page() {
  return <RequireAuth>{(orgId) => <GitHubPage orgId={orgId} />}</RequireAuth>;
}
