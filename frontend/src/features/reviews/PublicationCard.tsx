import type { PublicationInfo } from "@/lib/types";
import { Card, PublicationBadge, formatDateTime } from "@/components/ui";

/**
 * Publication status panel. Shows "published" only when the backend
 * row says so; the GitHub link appears only with a confirmed review id/url.
 */
export function PublicationCard({ publication }: { publication: PublicationInfo | null }) {
  if (!publication) {
    return (
      <Card className="px-5 py-5">
        <h2 className="text-base font-semibold">GitHub publication</h2>
        <p className="mt-2 text-sm text-neutral-500 dark:text-neutral-400">
          No publication attempt exists for this review yet.
        </p>
      </Card>
    );
  }

  return (
    <Card className="px-5 py-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">GitHub publication</h2>
        <PublicationBadge status={publication.status} />
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-4 text-sm">
        <div>
          <dt className="text-neutral-500 dark:text-neutral-400">Attempts</dt>
          <dd className="mt-0.5 font-medium">{publication.attempt_count}</dd>
        </div>
        <div>
          <dt className="text-neutral-500 dark:text-neutral-400">Published at</dt>
          <dd className="mt-0.5 font-medium">{formatDateTime(publication.published_at)}</dd>
        </div>
        {publication.next_retry_at ? (
          <div>
            <dt className="text-neutral-500 dark:text-neutral-400">Next retry</dt>
            <dd className="mt-0.5 font-medium">{formatDateTime(publication.next_retry_at)}</dd>
          </div>
        ) : null}
        {publication.failure_reason ? (
          <div>
            <dt className="text-neutral-500 dark:text-neutral-400">Failure reason</dt>
            <dd className="mt-0.5 font-medium">{publication.failure_reason}</dd>
          </div>
        ) : null}
      </dl>
      {publication.github_review_url ? (
        <p className="mt-4 text-sm">
          <a
            href={publication.github_review_url}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-accent hover:underline"
          >
            View the GitHub review →
          </a>
          {publication.github_review_id ? (
            <span className="ml-2 font-mono text-xs text-neutral-400">
              #{publication.github_review_id}
            </span>
          ) : null}
        </p>
      ) : (
        <p className="mt-4 text-sm text-neutral-500 dark:text-neutral-400">
          No GitHub review link yet. CodeScope shows this only after GitHub confirms creation.
        </p>
      )}
    </Card>
  );
}
