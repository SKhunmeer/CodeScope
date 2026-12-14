import Link from "next/link";
import type { PullRequestSummary } from "@/lib/types";
import {
  PublicationBadge,
  ReviewStatusBadge,
  formatDateTime,
  shortSha,
} from "@/components/ui";

export function PrStateLabel({ pr }: { pr: PullRequestSummary }) {
  if (pr.merged) return <span className="text-violet-600 dark:text-violet-400">Merged</span>;
  if (pr.draft) return <span className="text-neutral-500 dark:text-neutral-400">Draft</span>;
  return <span className="text-emerald-600 dark:text-emerald-400">Open</span>;
}

export function PullRequestRow({
  orgId,
  repoId,
  pr,
}: {
  orgId: string;
  repoId: string | null;
  pr: PullRequestSummary;
}) {
  const detailHref = repoId
    ? `/repositories/${repoId}/pull-requests/${pr.id}`
    : `/pull-requests/${pr.id}`;
  return (
    <li className="px-5 py-4 transition hover:bg-neutral-50 dark:hover:bg-neutral-800/50">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link
            href={detailHref}
            className="font-medium text-neutral-900 hover:text-accent dark:text-neutral-50"
          >
            {pr.title}
          </Link>
          <p className="mt-1 text-sm text-neutral-500 dark:text-neutral-400">
            <PrStateLabel pr={pr} />
            {" · #"}
            {pr.github_pr_number}
            {pr.author_login ? ` · by ${pr.author_login}` : ""}
            {" · "}
            {pr.head_branch} → {pr.base_branch}
          </p>
          <p className="mt-1 font-mono text-xs text-neutral-400">
            {shortSha(pr.head_sha)}
            {pr.html_url ? (
              <>
                {" · "}
                <a
                  href={pr.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-2 hover:text-accent"
                >
                  View on GitHub
                </a>
              </>
            ) : null}
            {" · updated "}
            {formatDateTime(pr.updated_at)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ReviewStatusBadge status={pr.review_status} />
          <PublicationBadge status={pr.publication_status} />
        </div>
      </div>
      {pr.latest_review_id ? (
        <p className="mt-2 text-xs">
          <Link
            href={`/reviews/${pr.latest_review_id}`}
            className="font-medium text-accent hover:underline"
          >
            Open latest AI review →
          </Link>
          <span className="text-neutral-400"> (org {orgId.slice(0, 8)}…)</span>
        </p>
      ) : null}
    </li>
  );
}
