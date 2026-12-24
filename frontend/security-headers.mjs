/**
 * Security response headers for the CodeScope frontend (Task 10).
 *
 * Pure helper so the same header policy is used by next.config.mjs and can
 * be unit-tested with vitest.
 */

const DEFAULT_API_BASE_URL = "http://localhost:8000";

function apiOrigin(apiBaseUrl) {
  const candidate = (apiBaseUrl || DEFAULT_API_BASE_URL).trim();
  try {
    return new URL(candidate).origin;
  } catch {
    // Malformed value: fall back to the default local API origin so the
    // policy stays valid instead of throwing at startup.
    return new URL(DEFAULT_API_BASE_URL).origin;
  }
}

function buildCsp({ isProduction, apiBaseUrl }) {
  const origin = apiOrigin(apiBaseUrl);
  const scriptSrc = ["'self'", "'unsafe-inline'"];
  const connectSrc = ["'self'", origin];
  if (!isProduction) {
    // Next.js dev mode uses eval-based HMR and a WebSocket connection.
    scriptSrc.push("'unsafe-eval'");
    connectSrc.push("ws:", "wss:");
  }
  const directives = [
    "default-src 'self'",
    `script-src ${scriptSrc.join(" ")}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src ${connectSrc.join(" ")}`,
    "manifest-src 'self'",
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ];
  if (isProduction) {
    directives.push("upgrade-insecure-requests");
  }
  return directives.join("; ");
}

/**
 * Build the header list applied to every frontend route.
 *
 * @param {{ nodeEnv?: string, apiBaseUrl?: string }} [options]
 * @returns {{ key: string, value: string }[]}
 */
export function buildSecurityHeaders(options = {}) {
  const isProduction = (options.nodeEnv ?? "development") === "production";
  const headers = [
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Referrer-Policy", value: "no-referrer" },
    {
      key: "Permissions-Policy",
      value: "camera=(), microphone=(), geolocation=(), browsing-topics=()",
    },
    { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
    { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
    {
      key: "Content-Security-Policy",
      value: buildCsp({ isProduction, apiBaseUrl: options.apiBaseUrl }),
    },
  ];
  if (isProduction) {
    headers.push({
      key: "Strict-Transport-Security",
      value: "max-age=31536000; includeSubDomains",
    });
  }
  return headers;
}
