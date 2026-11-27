/**
 * Pure attendance logic for the mobile app (no React Native imports), unit-tested with
 * Node's built-in test runner: `npm run test:logic`.
 *
 * Keep this file self-contained and free of TypeScript-only runtime syntax (no enums,
 * namespaces or constructor parameter properties) so Node can run it by stripping types.
 * Business rules (eligibility, expiry, single use) live on the server; this only decides
 * *when* to ask the server and what to show.
 */

/** Server timestamps of an issued QR credential, plus when the device received it. */
export interface QrTiming {
  expiresAtMs: number;
  serverTimeMs: number;
  receivedAtMs: number;
}

export function toQrTiming(
  credential: { expires_at: string; server_time: string },
  receivedAtMs: number,
): QrTiming {
  return {
    expiresAtMs: Date.parse(credential.expires_at),
    serverTimeMs: Date.parse(credential.server_time),
    receivedAtMs,
  };
}

/** Expiry expressed on the device clock (corrects for a wrong device clock). */
export function localExpiryMs(timing: QrTiming): number {
  const skew = timing.serverTimeMs - timing.receivedAtMs;
  return timing.expiresAtMs - skew;
}

export function qrSecondsRemaining(timing: QrTiming, nowMs: number): number {
  return Math.max(0, Math.floor((localExpiryMs(timing) - nowMs) / 1000));
}

export function isQrExpired(timing: QrTiming, nowMs: number): boolean {
  return nowMs >= localExpiryMs(timing);
}

/** Minimum spacing between QR requests: the server allows 12 per minute per account. */
export const MIN_ISSUE_INTERVAL_MS = 5_000;

/**
 * Milliseconds until the next automatic refresh: `marginSeconds` before expiry, but never
 * sooner than the rate limit allows after the last request.
 */
export function nextRefreshDelayMs(
  timing: QrTiming,
  nowMs: number,
  marginSeconds: number,
  lastIssueMs: number = timing.receivedAtMs,
): number {
  const dueAt = localExpiryMs(timing) - marginSeconds * 1000;
  const earliest = lastIssueMs + MIN_ISSUE_INTERVAL_MS;
  return Math.max(0, Math.max(dueAt, earliest) - nowMs);
}

/** Delay before a manual/foreground refresh is allowed (0 = now). */
export function issueCooldownMs(lastIssueMs: number | null, nowMs: number): number {
  if (lastIssueMs === null) return 0;
  return Math.max(0, lastIssueMs + MIN_ISSUE_INTERVAL_MS - nowMs);
}

/**
 * Retry delay after a failed request. Rate limiting (HTTP 429) backs off harder than other
 * errors; attempts start at 1. Capped at one minute.
 */
export function retryDelayMs(attempt: number, rateLimited: boolean): number {
  const base = rateLimited ? 15_000 : 3_000;
  const exponent = Math.max(0, Math.min(attempt - 1, 6));
  return Math.min(60_000, base * 2 ** exponent);
}

/**
 * Guards the camera scanner: one request at a time, and a code that was already sent is never
 * sent again. Codes are single use, so resending one can only fail ("already used") and would
 * replace the real result on screen while the member's phone is still in front of the camera.
 */
export interface ScanGuard {
  inFlight: boolean;
  /** payload -> when it was first sent (ms). */
  seen: Map<string, number>;
}

/** Longer than a code's lifetime (45 s), so a code is never resent while it could exist. */
export const SEEN_CODE_TTL_MS = 120_000;

export function createScanGuard(): ScanGuard {
  return { inFlight: false, seen: new Map() };
}

/** Returns true (and marks the guard busy) if this payload should be sent to the server. */
export function tryBeginScan(guard: ScanGuard, payload: string, nowMs: number): boolean {
  for (const [code, at] of guard.seen) if (nowMs - at > SEEN_CODE_TTL_MS) guard.seen.delete(code);
  if (guard.inFlight || guard.seen.has(payload)) return false;
  guard.inFlight = true;
  guard.seen.set(payload, nowMs);
  return true;
}

export function finishScan(guard: ScanGuard, _nowMs: number): void {
  guard.inFlight = false;
}

/** "Scan next": ready for another member. Codes already sent stay ignored (single use). */
export function resetScanGuard(guard: ScanGuard): void {
  guard.inFlight = false;
}

export function checkInErrorMessage(
  code: string | null | undefined,
  serverMessage: string | null | undefined,
  messages: Readonly<Record<string, string>>,
): string {
  if (code && Object.prototype.hasOwnProperty.call(messages, code)) return messages[code] as string;
  if (serverMessage && serverMessage.trim()) return serverMessage;
  return "Check-in failed. Please try again.";
}

/** Codes where retrying the same scan cannot succeed without the member doing something. */
export function needsFreshCode(code: string | null | undefined): boolean {
  return code === "qr_expired" || code === "qr_already_used" || code === "invalid_qr";
}

/** Tone for the result card. */
export function resultTone(code: string | null | undefined): "success" | "warning" | "danger" {
  if (!code) return "success";
  if (code === "already_checked_in" || needsFreshCode(code) || code === "rate_limited") {
    return "warning";
  }
  return "danger";
}
