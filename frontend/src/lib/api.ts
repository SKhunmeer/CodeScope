/**
 * Typed API client for the CodeScope backend.
 *
 * - Base URL: NEXT_PUBLIC_API_BASE_URL (default http://localhost:8000).
 * - Auth: httpOnly session cookie, sent with credentials: "include".
 * - CSRF: double-submit cookie read on POST login/logout only; all
 *   data endpoints are GET.
 * - Errors: ApiError carries status + code + safe message. Network
 *   failures (fetch rejection) map to code "network_error".
 */

import type {
  Installation,
  InstallationsResponse,
  MeResponse,
  Overview,
  Paginated,
  PublicationSummary,
  PullRequestDetail,
  PullRequestListResponse,
  RepositoryIndexResponse,
  RepositorySummary,
  ReviewDetailResponse,
  SyncReport,
} from "./types";

const BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

function readCsrfCookie(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("codescope_csrf="));
  return match ? decodeURIComponent(match.slice("codescope_csrf=".length)) : null;
}

async function parseError(response: Response): Promise<ApiError> {
  let code = "unknown_error";
  let message = `Request failed (${response.status})`;
  try {
    const body = (await response.json()) as {
      error?: { code?: string; message?: string };
      detail?: string;
    };
    if (body.error?.message) {
      message = body.error.message;
      code = body.error.code ?? code;
    } else if (typeof body.detail === "string" && body.detail) {
      message = body.detail;
      code = response.status === 401 ? "unauthorized" : response.status === 403 ? "forbidden" : "http_error";
    }
  } catch {
    // Non-JSON error body: keep the generic message above.
  }
  if (response.status === 401 && code === "unknown_error") code = "unauthorized";
  if (response.status === 403 && code === "unknown_error") code = "forbidden";
  if (response.status === 404 && code === "unknown_error") code = "not_found";
  return new ApiError(response.status, code, message);
}

interface RequestOptions {
  csrf?: boolean;
}

async function request<T>(path: string, init: RequestInit = {}, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  if (options.csrf) {
    const token = readCsrfCookie();
    if (token) headers.set("X-CSRF-Token", token);
  }

  let response: Response;
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      ...init,
      headers,
      credentials: "include",
    });
  } catch {
    throw new ApiError(0, "network_error", "Network error. Check that the backend is reachable, then retry.");
  }

  if (!response.ok) {
    throw await parseError(response);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
    login(email: string, password: string, csrfToken?: string | null): Promise<{ ok: boolean }> {
    return request("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      headers: csrfToken ? { "X-CSRF-Token": csrfToken } : undefined,
    });
  },

  register(
    input: { email: string; password: string; display_name?: string; organization_name?: string },
    csrfToken?: string | null,
  ): Promise<{ ok: boolean }> {
    return request("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(input),
      headers: csrfToken ? { "X-CSRF-Token": csrfToken } : undefined,
    });
  },

  /** Ensure a CSRF cookie exists (needed before first login POST). */
  async ensureCsrf(): Promise<string | null> {
    try {
      const res = await request<{ csrf_token: string }>("/api/v1/auth/csrf");
      return res.csrf_token;
    } catch {
      return null;
    }
  },

  logout(): Promise<{ ok: boolean }> {
    return request("/api/v1/auth/logout", { method: "POST" }, { csrf: true });
  },

  me(): Promise<MeResponse> {
    return request("/api/v1/auth/me");
  },

  overview(orgId: string): Promise<Overview> {
    return request(`/api/v1/organizations/${orgId}/overview`);
  },

  installations(orgId: string): Promise<InstallationsResponse> {
    return request(`/api/v1/organizations/${orgId}/installations`);
  },

  associateInstallation(orgId: string, githubInstallationId: number): Promise<Installation> {
    return request(
      `/api/v1/organizations/${orgId}/installations`,
      { method: "POST", body: JSON.stringify({ github_installation_id: githubInstallationId }) },
      { csrf: true },
    );
  },

  syncInstallation(orgId: string, installationRowId: string): Promise<SyncReport> {
    return request(
      `/api/v1/organizations/${orgId}/installations/${installationRowId}/sync`,
      { method: "POST" },
      { csrf: true },
    );
  },

  repositories(
    orgId: string,
    params: { search?: string; status?: string; limit?: number; offset?: number } = {},
  ): Promise<Paginated<RepositorySummary>> {
    return request(`/api/v1/organizations/${orgId}/repositories${query(params)}`);
  },

  repositoryPullRequests(
    orgId: string,
    repoId: string,
    params: { state?: string; search?: string; limit?: number; offset?: number } = {},
  ): Promise<PullRequestListResponse> {
    return request(
      `/api/v1/organizations/${orgId}/repositories/${repoId}/pull-requests${query(params)}`,
    );
  },

  repositoryIndex(orgId: string, repoId: string): Promise<RepositoryIndexResponse> {
    return request(`/api/v1/organizations/${orgId}/repositories/${repoId}/index`);
  },

  triggerRepositoryIndex(orgId: string, repoId: string): Promise<RepositoryIndexResponse> {
    return request(
      `/api/v1/organizations/${orgId}/repositories/${repoId}/index`,
      { method: "POST" },
      { csrf: true },
    );
  },

  pullRequest(orgId: string, prId: string): Promise<PullRequestDetail> {
    return request(`/api/v1/organizations/${orgId}/pull-requests/${prId}`);
  },

  review(orgId: string, reviewId: string): Promise<ReviewDetailResponse> {
    return request(`/api/v1/organizations/${orgId}/reviews/${reviewId}`);
  },

  publications(
    orgId: string,
    params: { status?: string; limit?: number; offset?: number } = {},
  ): Promise<Paginated<PublicationSummary>> {
    return request(`/api/v1/organizations/${orgId}/publications${query(params)}`);
  },
};

export { BASE_URL };
