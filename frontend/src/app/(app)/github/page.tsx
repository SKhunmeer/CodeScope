"use client";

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
        title="GitHub connection"
        description="GitHub App installations for your organization. No installation credentials are ever shown here."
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
          <section>
            <h2 className="mb-3 text-base font-semibold">Installations</h2>
            {(installs.data?.items.length ?? 0) === 0 ? (
              <EmptyState
                title="No GitHub App installation yet"
                message="Install the CodeScope GitHub App on your organization or personal account. Repositories you select there will appear in CodeScope automatically after the installation webhook is processed."
              />
            ) : (
              <Card>
                <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
                  {installs.data?.items.map((inst) => (
                    <li key={inst.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
                      <div>
                        <p className="font-medium">
                          {inst.account_login}
                          <span className="ml-2 text-xs font-normal text-neutral-500 dark:text-neutral-400">
                            {inst.account_type}
                          </span>
                        </p>
                        <p className="mt-0.5 font-mono text-xs text-neutral-400">
                          installation #{inst.github_installation_id}
                        </p>
                      </div>
                      <span
                        className={
                          inst.status === "active"
                            ? "rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:ring-emerald-900"
                            : "rounded-full bg-red-50 px-2.5 py-0.5 text-xs font-medium text-red-700 ring-1 ring-inset ring-red-200 dark:bg-red-950/40 dark:text-red-300 dark:ring-red-900"
                        }
                      >
                        {inst.status}
                      </span>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
          </section>

          <section>
            <h2 className="mb-3 text-base font-semibold">Repositories available to you</h2>
            {(repos.data?.items.length ?? 0) === 0 ? (
              <EmptyState
                title="No repositories synced yet"
                message="After installing the GitHub App and selecting repositories, they are synced into CodeScope by the backend worker."
              />
            ) : (
              <Card>
                <ul className="divide-y divide-neutral-100 dark:divide-neutral-800">
                  {repos.data?.items.map((repo) => (
                    <li key={repo.id} className="flex items-center justify-between px-5 py-3">
                      <span className="font-medium">{repo.full_name}</span>
                      <span className="text-xs text-neutral-500 dark:text-neutral-400">
                        {repo.is_private ? "Private" : "Public"} · {repo.pull_request_count} PR{repo.pull_request_count === 1 ? "" : "s"}
                      </span>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
            <p className="mt-3 text-xs text-neutral-400">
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
