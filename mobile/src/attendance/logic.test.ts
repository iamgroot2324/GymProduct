/// <reference types="node" />
/** Run with `npm run test:logic` (Node's built-in test runner; types are stripped by Node). */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  checkInErrorMessage,
  createScanGuard,
  finishScan,
  isQrExpired,
  issueCooldownMs,
  localExpiryMs,
  MIN_ISSUE_INTERVAL_MS,
  needsFreshCode,
  nextRefreshDelayMs,
  qrSecondsRemaining,
  resetScanGuard,
  SEEN_CODE_TTL_MS,
  resultTone,
  retryDelayMs,
  toQrTiming,
  tryBeginScan,
} from "./logic.ts";

const T0 = Date.parse("2026-11-27T10:00:00.000Z");

describe("QR timing", () => {
  test("uses server time to correct device clock skew", () => {
    // Device clock is 2 minutes behind the server.
    const received = T0 - 120_000;
    const timing = toQrTiming(
      { server_time: new Date(T0).toISOString(), expires_at: new Date(T0 + 45_000).toISOString() },
      received,
    );
    assert.equal(localExpiryMs(timing), received + 45_000);
    assert.equal(qrSecondsRemaining(timing, received), 45);
    assert.equal(qrSecondsRemaining(timing, received + 30_500), 14);
  });

  test("expiry is reported at and after the deadline, never negative", () => {
    const timing = toQrTiming(
      { server_time: new Date(T0).toISOString(), expires_at: new Date(T0 + 45_000).toISOString() },
      T0,
    );
    assert.equal(isQrExpired(timing, T0 + 44_999), false);
    assert.equal(isQrExpired(timing, T0 + 45_000), true);
    assert.equal(qrSecondsRemaining(timing, T0 + 90_000), 0);
  });

  test("refreshes the margin before expiry", () => {
    const timing = { expiresAtMs: T0 + 45_000, serverTimeMs: T0, receivedAtMs: T0 };
    assert.equal(nextRefreshDelayMs(timing, T0, 8), 37_000);
    assert.equal(nextRefreshDelayMs(timing, T0 + 40_000, 8), 0);
  });

  test("never refreshes faster than the rate limit allows", () => {
    // A very short-lived code must still wait the minimum interval after the last request.
    const timing = { expiresAtMs: T0 + 6_000, serverTimeMs: T0, receivedAtMs: T0 };
    assert.equal(nextRefreshDelayMs(timing, T0, 8), MIN_ISSUE_INTERVAL_MS);
    assert.equal(issueCooldownMs(T0, T0 + 1_000), MIN_ISSUE_INTERVAL_MS - 1_000);
    assert.equal(issueCooldownMs(T0, T0 + MIN_ISSUE_INTERVAL_MS), 0);
    assert.equal(issueCooldownMs(null, T0), 0);
  });
});

describe("retry backoff", () => {
  test("rate limiting backs off harder and is capped", () => {
    assert.equal(retryDelayMs(1, true), 15_000);
    assert.equal(retryDelayMs(2, true), 30_000);
    assert.equal(retryDelayMs(5, true), 60_000);
    assert.equal(retryDelayMs(1, false), 3_000);
    assert.equal(retryDelayMs(3, false), 12_000);
    assert.equal(retryDelayMs(50, false), 60_000);
  });
});

describe("scan guard", () => {
  test("allows one request at a time", () => {
    const guard = createScanGuard();
    assert.equal(tryBeginScan(guard, "gnx1.a", T0), true);
    assert.equal(tryBeginScan(guard, "gnx1.a", T0 + 10), false);
    assert.equal(tryBeginScan(guard, "gnx1.b", T0 + 10), false);
    finishScan(guard, T0 + 500);
    assert.equal(tryBeginScan(guard, "gnx1.b", T0 + 600), true);
  });

  test("never resends a code it already sent (codes are single use)", () => {
    const guard = createScanGuard();
    tryBeginScan(guard, "gnx1.a", T0);
    finishScan(guard, T0 + 300);
    assert.equal(tryBeginScan(guard, "gnx1.a", T0 + 10_000), false);
    assert.equal(tryBeginScan(guard, "gnx1.a", T0 + SEEN_CODE_TTL_MS), false);
    // Forgotten only long after the code could still be valid.
    assert.equal(tryBeginScan(guard, "gnx1.a", T0 + SEEN_CODE_TTL_MS + 1), true);
  });

  test("scan next clears the busy flag but keeps used codes ignored", () => {
    const guard = createScanGuard();
    tryBeginScan(guard, "gnx1.a", T0);
    resetScanGuard(guard);
    assert.equal(tryBeginScan(guard, "gnx1.a", T0 + 200), false);
    assert.equal(tryBeginScan(guard, "gnx1.b", T0 + 200), true);
  });
});

describe("error messages", () => {
  const messages = { qr_expired: "QR code expired.", member_suspended: "Member suspended." };

  test("known codes use the app's wording, unknown ones the server's", () => {
    assert.equal(checkInErrorMessage("qr_expired", "server text", messages), "QR code expired.");
    assert.equal(checkInErrorMessage("something_new", "Server says no.", messages), "Server says no.");
    assert.equal(checkInErrorMessage(null, "  ", messages), "Check-in failed. Please try again.");
    // Prototype keys are not treated as known codes.
    assert.equal(checkInErrorMessage("toString", "Server says no.", messages), "Server says no.");
  });

  test("classification for the result card", () => {
    assert.equal(needsFreshCode("qr_already_used"), true);
    assert.equal(needsFreshCode("member_suspended"), false);
    assert.equal(resultTone(null), "success");
    assert.equal(resultTone("already_checked_in"), "warning");
    assert.equal(resultTone("qr_expired"), "warning");
    assert.equal(resultTone("membership_expired"), "danger");
  });
});
