import { buildSecurityHeaders } from "./security-headers.mjs";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Do not advertise the framework in response headers.
  poweredByHeader: false,
  // Security headers for every frontend route. HSTS is added only when
  // NODE_ENV=production (the Docker runner sets it; `next start` sets it too).
  async headers() {
    return [
      {
        source: "/:path*",
        headers: buildSecurityHeaders({
          nodeEnv: process.env.NODE_ENV,
          apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL,
        }),
      },
    ];
  },
  // API calls go directly to the backend (CORS + credentialed cookies).
  // NEXT_PUBLIC_API_BASE_URL defaults to http://localhost:8000.
  async redirects() {
    return [
      { source: "/repositories", destination: "/app/repositories", permanent: false },
      { source: "/repositories/:repoId/pull-requests", destination: "/app/repositories/:repoId/pull-requests", permanent: false },
      { source: "/pull-requests/:prId", destination: "/app/pull-requests/:prId", permanent: false },
      { source: "/reviews/:reviewId", destination: "/app/reviews/:reviewId", permanent: false },
      { source: "/publications", destination: "/app/history", permanent: false },
      { source: "/activity", destination: "/app/history", permanent: false },
      { source: "/github", destination: "/app/settings", permanent: false },
    ];
  },
};

export default nextConfig;
