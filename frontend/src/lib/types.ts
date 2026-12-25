/**
 * Types mirroring the real backend API contract (FastAPI dashboard
 * endpoints, Task 7). Verified against backend/src/codescope/api/v1/.
 */

export interface Organization {
  id: string;
  name: string;
  slug: string;
  status: string;
}

export interface CurrentUser {
  id: string;
  email: string;
  display_name: string;
}

export interface MeResponse {
  user: CurrentUser;
  organizations: Organization[];
  csrf_token: string | null;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Overview {
  organization_id: string;
  installations: number;
  repositories: number;
  open_pull_requests: number;
  reviews_completed: number;
  reviews_failed: number;
  publications_pending: number;
  publications_published: number;
  publications_failed_or_superseded: number;
  recent_pull_requests: PullRequestSummary[];
}

export interface Installation {
  id: string;
  github_installation_id: number;
  account_login: string;
  account_type: string;
  status: string;
}

/** Response of GET /installations: { items } without pagination fields. */
export interface InstallationsResponse {
  items: Installation[];
}

export interface SyncReport {
  created: number;
  updated: number;
  unchanged: number;
  deactivated: number;
  reactivated: number;
  github_ids: number[];
}

export type IndexStatus = "pending" | "queued" | "indexing" | "ready" | "failed";

export interface RepositorySummary {
  id: string;
  name: string;
  full_name: string;
  default_branch: string;
  is_private: boolean;
  status: string;
  pull_request_count: number;
  index_status: IndexStatus | null;
  index_chunk_count: number;
  updated_at: string | null;
}

export interface RepositoryIndexInfo {
  id: string;
  status: IndexStatus;
  index_commit_sha: string | null;
  embedding_model: string | null;
  embedding_dimensions: number | null;
  file_count: number;
  chunk_count: number;
  attempt_count: number;
  requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  last_indexed_at: string | null;
  next_retry_at: string | null;
  last_error: string | null;
}

/** GET adds rag_enabled; POST (enqueue) returns the index shape only. */
export interface RepositoryIndexResponse {
  rag_enabled?: boolean;
  repository_id: string;
  status: IndexStatus | null;
  index: RepositoryIndexInfo | null;
}

export interface RepositoryRef {
  id: string;
  full_name: string;
  name: string;
  default_branch: string;
  status: string;
}

export interface PullRequestSummary {
  id: string;
  github_pr_number: number;
  title: string;
  state: string;
  merged: boolean;
  draft: boolean;
  author_login: string | null;
  head_branch: string;
  base_branch: string;
  head_sha: string;
  html_url: string | null;
  files_sync_state: string;
  updated_at: string | null;
  review_status: string | null;
  publication_status: string | null;
  latest_review_id?: string | null;
}

export interface PullRequestListResponse extends Paginated<PullRequestSummary> {
  repository: RepositoryRef;
}

export interface ReviewSummary {
  id: string;
  reviewed_commit_sha: string;
  status: string;
  provider_name: string;
  model_name: string;
  finding_count: number;
  files_reviewed: number;
  files_skipped: number;
  failure_reason: string | null;
  reviewed_at: string | null;
  is_current_head: boolean;
  publication_status: string | null;
}

export interface PullRequestDetail {
  pull_request: PullRequestSummary & {
    body: string | null;
    base_sha: string | null;
    changed_files_stored: number;
    files_expected_total: number | null;
  };
  repository_full_name: string | null;
  reviews: ReviewSummary[];
}

export interface Finding {
  id: string;
  filename: string;
  line_start: number | null;
  line_end: number | null;
  severity: string;
  category: string;
  title: string;
  explanation: string;
  evidence: string | null;
  suggested_fix: string | null;
  confidence: number;
  status: string;
  inline_status: string;
  inline_reason: string | null;
}

export interface ReviewResult {
  id: string;
  pull_request_id: string;
  pr_number: number | null;
  repository_full_name: string | null;
  reviewed_commit_sha: string;
  is_current_head: boolean;
  status: string;
  provider_name: string;
  model_name: string;
  prompt_version: string;
  rag_enabled: boolean;
  rag_chunk_count: number;
  rag_sources: RagSource[] | null;
  summary: string | null;
  finding_count: number;
  files_reviewed: number;
  files_skipped: number;
  failure_reason: string | null;
  reviewed_at: string | null;
}

/** Bounded repository-context source metadata stored on a review. */
export interface RagSource {
  chunk_id: string;
  file_path: string;
  start_line: number;
  end_line: number;
  symbol: string | null;
  similarity: number;
}

export interface PublicationInfo {
  id: string;
  status: string;
  github_review_id: number | null;
  github_review_url: string | null;
  attempt_count: number;
  failure_reason: string | null;
  next_retry_at: string | null;
  published_at: string | null;
}

export interface ReviewDetailResponse {
  review: ReviewResult;
  findings: Finding[];
  publication: PublicationInfo | null;
}

export interface PublicationSummary {
  id: string;
  review_id: string;
  pull_request_id: string;
  pr_number: number | null;
  repository_full_name: string | null;
  status: string;
  reviewed_commit_sha: string;
  github_review_id: number | null;
  github_review_url: string | null;
  attempt_count: number;
  failure_reason: string | null;
  next_retry_at: string | null;
  published_at: string | null;
}
