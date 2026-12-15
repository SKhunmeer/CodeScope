import type { PublicationInfo } from "@/lib/types";
import { Panel, PublicationBadge, formatDateTime } from "@/components/ui";

/**
 * Publication status panel. Shows "published" only when the backend
 * row says so; the GitHub link appears only with a confirmed review id/url.
 */
export function PublicationCard({ publication }: { publication: PublicationInfo | null }) {
  if (!publication) {
    return (
      <Panel className="px-4 py-4">
        <h2 className="text-sm font-semibold tracking-tight">GitHub publication</h2>
        <p className="mt-1.5 text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
          No publication attempt exists for this review yet.
        </p>
      </Panel>
    );
  }

  return (
    <Panel className="px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold tracking-tight">GitHub publication</h2>
        <PublicationBadge status={publication.status} />
      </div>
      <dl className="mt-4 space-y-3 text-sm">
        <div className="flex items-baseline justify-between gap-4">
          <dt className="text-zinc-500 dark:text-zinc-400">Attempts</dt>
          <dd className="font-medium">{publication.attempt_count}</dd>
        </div>
        <div className="flex items-baseline justify-between gap-4">
          <dt className="text-zinc-500 dark:text-zinc-400">Published at</dt>
          <dd className="text-right font-medium">{formatDateTime(publication.published_at)}</dd>
        </div>
        {publication.next_retry_at ? (
          <div className="flex items-baseline justify-between gap-4">
            <dt className="text-zinc-500 dark:text-zinc-400">Next retry</dt>
            <dd className="text-right font-medium">{formatDateTime(publication.next_retry_at)}</dd>
          </div>
        ) : null}
        {publication.failure_reason ? (
          <div className="flex items-baseline justify-between gap-4">
            <dt className="text-zinc-500 dark:text-zinc-400">Failure reason</dt>
            <dd className="text-right font-medium text-red-600 dark:text-red-400">
              {publication.failure_reason}
            </dd>
          </div>
        ) : null}
      </dl>
      {publication.github_review_url ? (
        <p className="mt-4 border-t border-zinc-100 pt-3 text-sm dark:border-white/[0.06]">
          <a
            href={publication.github_review_url}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-blue-600 hover:underline dark:text-blue-400"
          >
            View the GitHub review →
          </a>
          {publication.github_review_id ? (
            <span className="ml-2 font-mono text-xs text-zinc-400">#{publication.github_review_id}</span>
          ) : null}
        </p>
      ) : (
        <p className="mt-4 border-t border-zinc-100 pt-3 text-sm leading-relaxed text-zinc-500 dark:border-white/[0.06] dark:text-zinc-400">
          No GitHub review link yet. CodeScope shows this only after GitHub confirms creation.
        </p>
      )}
    </Panel>
  );
}
