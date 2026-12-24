import { describe, expect, it } from "vitest";
import { buildSecurityHeaders } from "../security-headers.mjs";
import nextConfig from "../next.config.mjs";

function headerMap(nodeEnv: string, apiBaseUrl?: string): Record<string, string> {
  return Object.fromEntries(
    buildSecurityHeaders({ nodeEnv, apiBaseUrl }).map((h) => [h.key, h.value]),
  );
}

describe("buildSecurityHeaders", () => {
  it("sets baseline security headers in every environment", () => {
    for (const env of ["development", "production"]) {
      const headers = headerMap(env);
      expect(headers["X-Content-Type-Options"]).toBe("nosniff");
      expect(headers["X-Frame-Options"]).toBe("DENY");
      expect(headers["Referrer-Policy"]).toBe("no-referrer");
      expect(headers["Permissions-Policy"]).toContain("camera=()");
      expect(headers["Cross-Origin-Opener-Policy"]).toBe("same-origin");
      expect(headers["Cross-Origin-Resource-Policy"]).toBe("same-origin");
      expect(headers["Content-Security-Policy"]).toBeTruthy();
    }
  });

  it("adds HSTS only in production", () => {
    expect(headerMap("production")["Strict-Transport-Security"]).toBe(
      "max-age=31536000; includeSubDomains",
    );
    expect(headerMap("development")["Strict-Transport-Security"]).toBeUndefined();
  });

  it("builds a CSP that allows the configured API origin and blocks framing/objects", () => {
    const csp = headerMap("production", "https://api.example.com/")["Content-Security-Policy"];
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("connect-src 'self' https://api.example.com");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("base-uri 'self'");
    expect(csp).toContain("form-action 'self'");
    expect(csp).toContain("upgrade-insecure-requests");
  });

  it("uses the default local API origin for missing or malformed values", () => {
    const missing = headerMap("production")["Content-Security-Policy"];
    expect(missing).toContain("connect-src 'self' http://localhost:8000");
    const malformed = headerMap("production", "not a url")["Content-Security-Policy"];
    expect(malformed).toContain("connect-src 'self' http://localhost:8000");
  });

  it("relaxes eval and websockets only in development", () => {
    const dev = headerMap("development")["Content-Security-Policy"];
    expect(dev).toContain("'unsafe-eval'");
    expect(dev).toContain("ws:");
    expect(dev).not.toContain("upgrade-insecure-requests");

    const prod = headerMap("production")["Content-Security-Policy"];
    expect(prod).not.toContain("'unsafe-eval'");
    expect(prod).not.toContain("ws:");
  });
});

describe("next config", () => {
  it("disables X-Powered-By", () => {
    expect(nextConfig.poweredByHeader).toBe(false);
  });

  it("applies security headers to every route", async () => {
    const rules = await nextConfig.headers!();
    expect(rules).toHaveLength(1);
    expect(rules[0].source).toBe("/:path*");
    const keys = rules[0].headers.map((h) => h.key);
    expect(keys).toContain("Content-Security-Policy");
    expect(keys).toContain("X-Frame-Options");
    expect(keys).toContain("X-Content-Type-Options");
    expect(keys).toContain("Referrer-Policy");
  });
});
