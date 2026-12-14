import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/lib/api";

afterEach(() => {
  vi.restoreAllMocks();
});

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  it("sends credentials and parses a typed list response", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(200, { items: [], total: 0, limit: 25, offset: 0 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.repositories("org-1", { limit: 25, offset: 0 });
    expect(result.total).toBe(0);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.credentials).toBe("include");
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/organizations/org-1/repositories");
  });

  it("maps 401 to an unauthorized ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse(401, { detail: "Not authenticated" })),
    );
    await expect(api.me()).rejects.toMatchObject({ status: 401, code: "unauthorized" });
  });

  it("maps network failures to network_error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed to fetch")));
    await expect(api.overview("org-1")).rejects.toBeInstanceOf(ApiError);
    await expect(api.overview("org-1")).rejects.toMatchObject({ code: "network_error" });
  });
});
