/**
 * Validate a post-login redirect target. Only same-origin relative paths are allowed,
 * preventing open redirects such as `?next=https://evil.example` or `?next=//evil.example`.
 */
export function safeNext(next: string | null | undefined, fallback = "/dashboard"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return fallback;
  }
  return next;
}
