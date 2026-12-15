import Link from "next/link";
import type { PullRequestSummary } from "@/lib/types";
import {
  PublicationBadge,
  ReviewStatusBadge,
  formatDateShort,
  shortSha,
} from "@/components/ui";

export function PrStateLabel({ pr }: { pr: PullRequestSummary }) {
  if (pr.merged) return <span className="text-violet-600 dark:text-violet-400">Merged</span>;
  if (pr.draft) return <span className="text-zinc-500 dark:text-zinc-400">Draft</span>;
  return <span className="text-emerald-600 dark:text-emerald-400">Open</span>;
}

export function PullRequestRow({
  repoId,
  pr,
}: {
  orgId?: string;
  repoId: string | null;
  pr: PullRequestSummary;
}) {
  const detailHref = repoId
    ? `/app/repositories/${repoId}/pull-requests/${pr.id}`
    : `/app/pull-requests/${pr.id}`;
  return (
    <li className="px-4 py-3 transition hover:bg-zinc-50 dark:hover:bg-white/[0.02]">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 max-w-xl">
          <Link
            href={detailHref}
            className="text-sm font-medium text-zinc-900 hover:text-blue-600 dark:text-zinc-50 dark:hover:text-blue-400"
          >
            {pr.title}
          </Link>
          <p className="mt-1 truncate text-[13px] text-zinc-500 dark:text-zinc-400">
            <PrStateLabel pr={pr} />
            {" · #"}
            {pr.github_pr_number}
            {pr.author_login ? ` · ${pr.author_login}` : ""}
            {" · "}
            <span className="font-mono text-xs">
              {pr.head_branch} → {pr.base_branch}
            </span>
          </p>
        </div>
        <div className="flex items-center gap-4 text-right">
          <div className="hidden sm:block">
            <ReviewStatusBadge status={pr.review_status} />
          </div>
          <div className="hidden sm:block">
            <PublicationBadge status={pr.publication_status} />
          </div>
          <div className="text-right">
            <p className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
              {shortSha(pr.head_sha)}
            </p>
            <p className="mt-0.5 text-xs text-zinc-400 dark:text-zinc-500">
              {formatDateShort(pr.updated_at)}
            </p>
          </div>
        </div>
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs sm:hidden">
        <ReviewStatusBadge status={pr.review_status} />
        <PublicationBadge status={pr.publication_status} />
      </div>
      {pr.latest_review_id ? (
        <p className="mt-1.5 text-xs">
          <Link
            href={`/app/reviews/${pr.latest_review_id}`}
            className="font-medium text-blue-600 hover:underline dark:text-blue-400"
          >
            Latest AI review →
          </Link>
          {pr.html_url ? (
            <>
              {" · "}
              <a
                href={pr.html_url}
                target="_blank"
                rel="noreferrer"
                className="text-zinc-500 underline-offset-2 hover:text-blue-600 hover:underline dark:text-zinc-400 dark:hover:text-blue-400"
              >
                GitHub
              </a>
            </>
          ) : null}
        </p>
      ) : pr.html_url ? (
        <p className="mt-1.5 text-xs">
          <a
            href={pr.html_url}
            target="_blank"
            rel="noreferrer"
            className="text-zinc-500 underline-offset-2 hover:text-blue-600 hover:underline dark:text-zinc-400 dark:hover:text-blue-400"
          >
            View on GitHub
          </a>
        </p>
      ) : null}
    </li>
  );
}
