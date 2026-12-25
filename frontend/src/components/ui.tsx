"use client";

import type { ReactNode } from "react";
import { ApiError } from "@/lib/api";

export function Panel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={`rounded-lg border border-zinc-200 bg-white dark:border-white/10 dark:bg-ink-900 ${className}`}
    >
      {children}
    </div>
  );
}

/** Backwards-compatible alias for existing imports. */
export const Card = Panel;

export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  eyebrow?: string;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        {eyebrow ? (
          <p className="text-xs font-medium uppercase tracking-[0.08em] text-zinc-400 dark:text-zinc-500">
            {eyebrow}
          </p>
        ) : null}
        <h1 className="mt-0.5 truncate text-[22px] font-semibold leading-7 tracking-tight text-zinc-900 dark:text-zinc-50">
          {title}
        </h1>
        {description ? (
          <p className="mt-1 max-w-2xl text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      aria-hidden
      className={`animate-pulse rounded-md bg-zinc-200/70 dark:bg-white/[0.06] ${className}`}
    />
  );
}

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="space-y-3" aria-label={label}>
      <span className="sr-only">{label}</span>
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-40 w-full" />
      <Skeleton className="h-40 w-full" />
    </div>
  );
}

export function EmptyState({
  title,
  message,
  action,
}: {
  title: string;
  message: string;
  action?: ReactNode;
}) {
  return (
    <Panel className="border-dashed px-6 py-12 text-center dark:border-white/10">
      <h2 className="text-sm font-medium text-zinc-900 dark:text-zinc-100">{title}</h2>
      <p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
        {message}
      </p>
      {action ? <div className="mt-5">{action}</div> : null}
    </Panel>
  );
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Your session has expired. Sign in again to continue.";
    if (error.status === 403) return "You do not have access to this data.";
    if (error.status === 404) return "The requested item was not found.";
    if (error.code === "network_error") return error.message;
    return error.message || "The request failed. Please retry.";
  }
  return "Something went wrong. Please retry.";
}

export function ErrorState({
  error,
  onRetry,
  title = "Could not load this data",
}: {
  error: unknown;
  onRetry?: () => void;
  title?: string;
}) {
  return (
    <Panel className="border-red-200 px-6 py-10 text-center dark:border-red-500/20">
      <h2 className="text-sm font-medium text-red-700 dark:text-red-300">{title}</h2>
      <p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">
        {errorText(error)}
      </p>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 rounded-md border border-zinc-300 px-3.5 py-1.5 text-sm font-medium text-zinc-800 transition hover:bg-zinc-50 dark:border-white/15 dark:text-zinc-100 dark:hover:bg-white/[0.04]"
        >
          Retry
        </button>
      ) : null}
    </Panel>
  );
}

export function StaleBanner({ isStale, onRefresh }: { isStale: boolean; onRefresh: () => void }) {
  if (!isStale) return null;
  return (
    <div
      role="status"
      className="mb-4 flex items-center justify-between gap-3 rounded-md border border-amber-200 bg-amber-50 px-3.5 py-2 text-sm text-amber-900 dark:border-amber-500/20 dark:bg-amber-950/25 dark:text-amber-200"
    >
      <span>Showing older data. Refresh to load the latest.</span>
      <button type="button" onClick={onRefresh} className="font-medium underline underline-offset-2">
        Refresh
      </button>
    </div>
  );
}

/** Status is a small dot plus plain text. Never a pastel fill. */
function StatusBadge({ label, dotClass }: { label: string; dotClass: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-medium text-zinc-600 dark:text-zinc-300">
      <span aria-hidden className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`} />
      {label}
    </span>
  );
}

export function ReviewStatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <StatusBadge label="No review" dotClass="bg-zinc-400 dark:bg-zinc-600" />;
  const dots: Record<string, string> = {
    completed: "bg-emerald-500",
    failed: "bg-red-500",
  };
  return <StatusBadge label={status} dotClass={dots[status] ?? "bg-zinc-400"} />;
}

export function IndexStatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <StatusBadge label="Not indexed" dotClass="bg-zinc-400 dark:bg-zinc-600" />;
  const dots: Record<string, string> = {
    ready: "bg-emerald-500",
    failed: "bg-red-500",
    pending: "bg-amber-500",
    queued: "bg-blue-500",
    indexing: "bg-blue-500",
  };
  return <StatusBadge label={status} dotClass={dots[status] ?? "bg-zinc-400"} />;
}

export function PublicationBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <StatusBadge label="Not published" dotClass="bg-zinc-400 dark:bg-zinc-600" />;
  const dots: Record<string, string> = {
    published: "bg-emerald-500",
    partially_published: "bg-amber-500",
    pending: "bg-blue-500",
    publishing: "bg-blue-500",
    reconciling: "bg-violet-500",
    retry: "bg-amber-500",
    failed: "bg-red-500",
    superseded: "bg-zinc-400",
  };
  const labels: Record<string, string> = {
    partially_published: "partially published",
    pending: "pending",
    publishing: "publishing",
    reconciling: "reconciling",
    retry: "retry scheduled",
    published: "published",
    failed: "failed",
    superseded: "superseded",
  };
  return <StatusBadge label={labels[status] ?? status} dotClass={dots[status] ?? "bg-zinc-400"} />;
}

const SEVERITY_DOTS: Record<string, string> = {
  critical: "bg-red-500",
  high: "bg-orange-500",
  medium: "bg-amber-500",
  low: "bg-sky-500",
  info: "bg-zinc-400",
};

export function SeverityBadge({ severity }: { severity: string }) {
  return (
    <StatusBadge label={severity} dotClass={SEVERITY_DOTS[severity] ?? "bg-zinc-400"} />
  );
}

export function shortSha(sha: string): string {
  return sha.length > 7 ? sha.slice(0, 7) : sha;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function relativeTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return formatDateShort(value);
}

export function formatDateShort(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}
