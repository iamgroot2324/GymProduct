/**
 * Runtime configuration. EXPO_PUBLIC_* variables are inlined into the bundle at build
 * time, so never put secrets in them. See .env.example for per-device values.
 */
const DEFAULT_API_URL = "http://localhost:8000";

function readApiUrl(): string {
  const value = process.env.EXPO_PUBLIC_API_URL?.trim();
  if (!value) return DEFAULT_API_URL;
  if (!/^https?:\/\//.test(value)) {
    throw new Error(`EXPO_PUBLIC_API_URL must start with http:// or https:// (got "${value}").`);
  }
  return value.replace(/\/+$/, "");
}

/** GymNexus API origin, without the /api/v1 suffix. */
export const API_URL = readApiUrl();
