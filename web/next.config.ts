import path from "node:path";
import type { NextConfig } from "next";

const securityHeaders = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  // Invitation links carry a secret token in the query string: never leak full URLs.
  { key: "Referrer-Policy", value: "no-referrer" },
  // The attendance scanner needs the camera. Allowed for this origin only (never for frames or
  // other origins; X-Frame-Options already forbids framing). It must be document-wide because
  // client-side navigation keeps the policy of the page that was loaded first (e.g. /login).
  // The browser still asks the user before any camera access.
  { key: "Permissions-Policy", value: "camera=(self), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // The shared API client (../packages/api-client) ships TypeScript sources.
  transpilePackages: ["@gymnexus/api-client"],
  experimental: {
    // npm links the shared package into node_modules; let Turbopack follow that link.
    turbopackAdditionalRoots: {
      sharedPackages: { path: path.join(__dirname, "../packages") },
    },
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
