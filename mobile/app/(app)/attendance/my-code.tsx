import {
  describeError,
  type Eligibility,
  formatInGymTime,
  isApiError,
  QR_REFRESH_MARGIN_SECONDS,
} from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, AppState, StyleSheet, Text, View } from "react-native";
import QRCode from "react-native-qrcode-svg";

import {
  isQrExpired,
  issueCooldownMs,
  nextRefreshDelayMs,
  qrSecondsRemaining,
  type QrTiming,
  retryDelayMs,
  toQrTiming,
} from "../../../src/attendance/logic";
import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

interface ShownCode {
  payload: string;
  timing: QrTiming;
}

/**
 * The member's dynamic check-in code. Each code works once and expires after ~45 seconds;
 * the screen fetches a new one shortly before expiry, when the app returns to the
 * foreground, or on request. The code is hidden whenever the screen is not visible.
 * Whether the member may enter is decided by the server when staff scan it.
 */
export default function MyCheckInCodeScreen() {
  const { gymId, activeMembership, can } = useGym();
  const timeZone = activeMembership?.gym.timezone ?? "UTC";
  const [code, setCode] = useState<ShownCode | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [eligibility, setEligibility] = useState<Eligibility | null>(null);
  const [eligibilityError, setEligibilityError] = useState<string | null>(null);

  const focusedRef = useRef(false);
  const inFlightRef = useRef(false);
  const lastIssueRef = useRef<number | null>(null);
  const attemptRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const issueRef = useRef<() => Promise<void>>(async () => undefined);

  const clearTimer = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  }, []);

  const schedule = useCallback(
    (delayMs: number) => {
      clearTimer();
      timerRef.current = setTimeout(() => void issueRef.current(), delayMs);
    },
    [clearTimer],
  );

  const issue = useCallback(async () => {
    if (!gymId || inFlightRef.current || !focusedRef.current) return;
    const cooldown = issueCooldownMs(lastIssueRef.current, Date.now());
    if (cooldown > 0) {
      schedule(cooldown);
      return;
    }
    inFlightRef.current = true;
    setLoading(true);
    lastIssueRef.current = Date.now();
    try {
      const credential = await api.me.attendanceQr(gymId);
      const timing = toQrTiming(credential, Date.now());
      if (!focusedRef.current) return;
      attemptRef.current = 0;
      setCode({ payload: credential.payload, timing });
      setError(null);
      setBlocked(false);
      schedule(
        nextRefreshDelayMs(timing, Date.now(), QR_REFRESH_MARGIN_SECONDS, lastIssueRef.current),
      );
    } catch (issueError) {
      if (!focusedRef.current) return;
      attemptRef.current += 1;
      const status = isApiError(issueError) ? issueError.status : 0;
      if (status === 401 || status === 403 || status === 404) {
        // Not a member-app login for this gym (or access removed): retrying cannot help.
        setBlocked(true);
        setCode(null);
        setError(describeError(issueError));
        return;
      }
      const limited = status === 429;
      setError(
        limited
          ? "Too many refreshes. A new code will appear in a moment."
          : `${describeError(issueError)} Retrying…`,
      );
      schedule(retryDelayMs(attemptRef.current, limited));
    } finally {
      inFlightRef.current = false;
      setLoading(false);
    }
  }, [gymId, schedule]);

  useEffect(() => {
    issueRef.current = issue;
  }, [issue]);

  const loadEligibility = useCallback(async () => {
    if (!gymId) return;
    try {
      setEligibility(await api.me.eligibility(gymId));
      setEligibilityError(null);
    } catch (loadError) {
      setEligibilityError(describeError(loadError));
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      focusedRef.current = true;
      void issueRef.current();
      void loadEligibility();
      const ticker = setInterval(() => setNow(Date.now()), 1000);
      const appState = AppState.addEventListener("change", (state) => {
        if (state === "active") {
          void issueRef.current();
          void loadEligibility();
        } else {
          // Never leave a usable code on screen in the background / app switcher.
          clearTimer();
          setCode(null);
        }
      });
      return () => {
        focusedRef.current = false;
        clearInterval(ticker);
        appState.remove();
        clearTimer();
        setCode(null);
      };
    }, [clearTimer, loadEligibility]),
  );

  if (!can("self:attendance") || !activeMembership?.member_id) {
    return (
      <EmptyState
        title="Not available"
        message="Check-in codes are for member accounts. Ask your gym to invite you to the member app."
      />
    );
  }

  const expired = code ? isQrExpired(code.timing, now) : true;
  const secondsLeft = code ? qrSecondsRemaining(code.timing, now) : 0;

  return (
    <Screen edges={["bottom"]}>
      <Text style={typography.subtitle}>
        Show this code at the front desk. It changes automatically and works only once.
      </Text>

      <View style={styles.qrBox} accessible accessibilityLabel="Your check-in QR code">
        {code && !expired ? (
          <>
            <QRCode value={code.payload} size={240} ecl="M" quietZone={12} backgroundColor="#FFFFFF" />
            <Text style={styles.countdown} accessibilityLiveRegion="polite">
              {secondsLeft > QR_REFRESH_MARGIN_SECONDS
                ? `Valid for ${secondsLeft} s`
                : "Refreshing…"}
            </Text>
          </>
        ) : blocked ? (
          <Text style={typography.body}>No code available.</Text>
        ) : (
          <View style={styles.placeholder}>
            <ActivityIndicator color={colors.primary} />
            <Text style={typography.small}>{loading ? "Getting a fresh code…" : "Code expired - getting a new one…"}</Text>
          </View>
        )}
      </View>

      <ErrorBanner message={error} />
      <Button
        title="Refresh code"
        variant="secondary"
        loading={loading}
        disabled={blocked}
        onPress={() => {
          attemptRef.current = 0;
          void issueRef.current();
        }}
      />

      <Card>
        <SectionTitle>Membership</SectionTitle>
        {eligibilityError ? <Text style={styles.warning}>{eligibilityError}</Text> : null}
        {eligibility ? (
          <>
            <View style={styles.row}>
              <Badge
                label={eligibility.allowed ? "Can check in" : "Cannot check in"}
                tone={eligibility.allowed ? "success" : "danger"}
              />
              {eligibility.membership_status === "grace" ? <Badge label="Grace period" tone="warning" /> : null}
            </View>
            {!eligibility.allowed ? (
              <Text style={styles.warning}>
                {eligibility.message} The front desk will not be able to check you in until this is
                resolved.
              </Text>
            ) : null}
            <Field label="Plan" value={eligibility.plan_name} />
            <Field
              label="Valid until"
              value={eligibility.end_date ? formatInGymTime(`${eligibility.end_date}T12:00:00Z`, timeZone, { dateOnly: true }) : null}
            />
            {eligibility.visits_allowed !== null ? (
              <Field
                label="Visits"
                value={`${eligibility.visits_used ?? 0} of ${eligibility.visits_allowed} used`}
              />
            ) : null}
            {eligibility.access_restrictions ? (
              <Field label="Access" value={eligibility.access_restrictions} />
            ) : null}
          </>
        ) : !eligibilityError ? (
          <ActivityIndicator color={colors.primary} />
        ) : null}
      </Card>
    </Screen>
  );
}

const styles = StyleSheet.create({
  qrBox: {
    alignItems: "center",
    justifyContent: "center",
    minHeight: 320,
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.lg,
    gap: spacing.md,
  },
  placeholder: { alignItems: "center", gap: spacing.sm },
  countdown: { fontSize: 16, fontWeight: "600", color: colors.text },
  warning: { color: colors.danger, fontSize: 14 },
  row: { flexDirection: "row", gap: spacing.sm, flexWrap: "wrap" },
});
