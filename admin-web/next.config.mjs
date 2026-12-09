/** @type {import('next').NextConfig} */
// In production Caddy routes /api/admin/* to the API on the admin host (Detailed Design 6.7).
// For local runs and E2E, API_INTERNAL_URL makes Next proxy /api/admin/* to the API instead.
const apiUrl = process.env.API_INTERNAL_URL;

const nextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return apiUrl
      ? [{ source: "/api/admin/:path*", destination: `${apiUrl}/api/admin/:path*` }]
      : [];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
