import {
  type CheckInResult,
  CHECK_IN_ERROR_MESSAGES,
  describeError,
  formatInGymTime,
  isApiError,
  isGymNexusQr,
  type RefusedMember,
} from "@gymnexus/api-client";
import { type BarcodeScanningResult, CameraView, useCameraPermissions } from "expo-camera";
import { useIsFocused } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, AppState, Linking, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import {
  checkInErrorMessage,
  createScanGuard,
  finishScan,
  resetScanGuard,
  resultTone,
  tryBeginScan,
} from "../../../src/attendance/logic";
import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

type ScanOutcome =
  | { kind: "success"; result: CheckInResult }
  | { kind: "refused"; code: string; message: string; member: RefusedMember | null }
  | { kind: "checked_out"; name: string };

function refusedMember(error: unknown): RefusedMember | null {
  if (!isApiError(error)) return null;
  const first = error.details[0] as unknown as { member?: RefusedMember } | undefined;
  return first?.member ?? null;
}

/**
 * Front-desk scanner. The camera only reads the code; the server validates and consumes it
 * and decides eligibility. One request runs at a time, and the same code is ignored for a
 * few seconds after its result because cameras report it many times per second.
 */
export default function ScanScreen() {
  const { gymId, activeMembership, can } = useGym();
  const timeZone = activeMembership?.gym.timezone ?? "UTC";
  const focused = useIsFocused();
  const [appActive, setAppActive] = useState(AppState.currentState === "active");
  const [permission, requestPermission] = useCameraPermissions();
  const [processing, setProcessing] = useState(false);
  const [outcome, setOutcome] = useState<ScanOutcome | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [checkingOut, setCheckingOut] = useState(false);
  const guard = useRef(createScanGuard());

  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) => setAppActive(state === "active"));
    return () => subscription.remove();
  }, []);

  const handleScan = useCallback(
    async ({ data }: BarcodeScanningResult) => {
      if (!gymId) return;
      if (!isGymNexusQr(data)) {
        setHint("That is not a GymNexus check-in code.");
        return;
      }
      if (!tryBeginScan(guard.current, data.trim(), Date.now())) return;
      setHint(null);
      setProcessing(true);
      try {
        const result = await api.attendance.scan(gymId, data.trim());
        setOutcome({ kind: "success", result });
      } catch (error) {
        const code = isApiError(error) ? error.code : "network_error";
        setOutcome({
          kind: "refused",
          code,
          message: isApiError(error)
            ? checkInErrorMessage(code, error.message, CHECK_IN_ERROR_MESSAGES)
            : describeError(error),
          member: refusedMember(error),
        });
      } finally {
        finishScan(guard.current, Date.now());
        setProcessing(false);
      }
    },
    [gymId],
  );

  async function checkOut(recordId: string, name: string) {
    if (!gymId) return;
    setCheckingOut(true);
    try {
      await api.attendance.checkOut(gymId, recordId);
      setOutcome({ kind: "checked_out", name });
    } catch (error) {
      setOutcome({ kind: "refused", code: "check_out_failed", message: describeError(error), member: null });
    } finally {
      setCheckingOut(false);
    }
  }

  function scanNext() {
    resetScanGuard(guard.current);
    setOutcome(null);
    setHint(null);
  }

  if (!can("attendance:check_in")) {
    return <EmptyState title="No access" message="Your role cannot check members in." />;
  }
  if (!permission) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.primary} />
      </View>
    );
  }
  if (!permission.granted) {
    return (
      <SafeAreaView style={styles.permission} edges={["bottom"]}>
        <Text style={typography.title} accessibilityRole="header">
          Camera access needed
        </Text>
        <Text style={typography.subtitle}>
          The scanner reads members&apos; check-in QR codes with the camera. Nothing is recorded or
          stored.
        </Text>
        {permission.canAskAgain ? (
          <Button title="Allow camera" onPress={() => void requestPermission()} />
        ) : (
          <>
            <Text style={styles.denied}>
              Camera access was denied. Enable it for GymNexus in your device settings, or use
              manual check-in on the web dashboard.
            </Text>
            <Button title="Open settings" onPress={() => void Linking.openSettings()} />
          </>
        )}
      </SafeAreaView>
    );
  }

  const cameraOn = focused && appActive;

  return (
    <SafeAreaView style={styles.container} edges={["bottom"]}>
      <View style={styles.cameraBox}>
        {cameraOn ? (
          <CameraView
            style={StyleSheet.absoluteFill}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
            onBarcodeScanned={processing || outcome ? undefined : (result) => void handleScan(result)}
            accessibilityLabel="Camera viewfinder for check-in QR codes"
          />
        ) : null}
        <View style={styles.frame} pointerEvents="none" />
        {processing ? (
          <View style={styles.busy}>
            <ActivityIndicator color={colors.onPrimary} size="large" />
            <Text style={styles.busyText}>Checking…</Text>
          </View>
        ) : null}
      </View>

      <View style={styles.panel}>
        {hint && !outcome ? <Text style={typography.small}>{hint}</Text> : null}
        {!outcome && !hint ? (
          <Text style={typography.subtitle}>Point the camera at the member&apos;s check-in code.</Text>
        ) : null}
        {outcome ? (
          <ResultCard
            outcome={outcome}
            timeZone={timeZone}
            checkingOut={checkingOut}
            onCheckOut={checkOut}
          />
        ) : null}
        {outcome ? <Button title="Scan next member" onPress={scanNext} /> : null}
      </View>
    </SafeAreaView>
  );
}

function ResultCard({
  outcome,
  timeZone,
  checkingOut,
  onCheckOut,
}: {
  outcome: ScanOutcome;
  timeZone: string;
  checkingOut: boolean;
  onCheckOut: (recordId: string, name: string) => void;
}) {
  if (outcome.kind === "checked_out") {
    return (
      <View style={[styles.card, styles.success]} accessibilityRole="alert">
        <Text style={styles.cardTitle}>Checked out</Text>
        <Text style={typography.body}>{outcome.name}</Text>
      </View>
    );
  }
  if (outcome.kind === "success") {
    const { member, record } = outcome.result;
    return (
      <View style={[styles.card, styles.success]} accessibilityRole="alert">
        <Text style={styles.cardTitle}>Checked in ✓</Text>
        <Text style={styles.name}>{member.full_name}</Text>
        <Text style={typography.small}>
          {member.member_code} · {formatInGymTime(record.check_in_at, timeZone, { timeOnly: true })}
        </Text>
        <Text style={typography.body}>
          {member.plan_name ?? "Membership"}
          {member.valid_until ? ` · valid until ${member.valid_until}` : ""}
          {member.membership_status === "grace" ? " · grace period" : ""}
        </Text>
        {member.visits_allowed !== null ? (
          <Text style={typography.body}>
            Visit {member.visits_used ?? 0} of {member.visits_allowed}
          </Text>
        ) : null}
        {member.access_restrictions ? (
          <Text style={styles.restriction}>Access: {member.access_restrictions}</Text>
        ) : null}
      </View>
    );
  }
  const tone = resultTone(outcome.code);
  const openRecord = outcome.code === "already_checked_in" ? outcome.member?.open_record_id : undefined;
  return (
    <View style={[styles.card, tone === "danger" ? styles.danger : styles.warning]} accessibilityRole="alert">
      <Text style={styles.cardTitle}>{outcome.message}</Text>
      {outcome.member ? (
        <Text style={typography.body}>
          {outcome.member.full_name} · {outcome.member.member_code}
        </Text>
      ) : null}
      {outcome.member?.plan_name ? (
        <Text style={typography.small}>
          {outcome.member.plan_name}
          {outcome.member.valid_until ? ` · until ${outcome.member.valid_until}` : ""}
        </Text>
      ) : null}
      {openRecord && outcome.member ? (
        <Button
          title={`Check out ${outcome.member.full_name}`}
          variant="secondary"
          loading={checkingOut}
          onPress={() => onCheckOut(openRecord, outcome.member?.full_name ?? "Member")}
        />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.background },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  permission: { flex: 1, padding: spacing.xl, gap: spacing.lg, justifyContent: "center" },
  denied: { color: colors.danger, fontSize: 15 },
  cameraBox: { height: 340, backgroundColor: "#000", alignItems: "center", justifyContent: "center" },
  frame: {
    width: 220,
    height: 220,
    borderWidth: 3,
    borderColor: "#FFFFFF",
    borderRadius: radius.lg,
    opacity: 0.8,
  },
  busy: { ...StyleSheet.absoluteFill, backgroundColor: "rgba(0,0,0,0.5)", alignItems: "center", justifyContent: "center", gap: spacing.sm },
  busyText: { color: colors.onPrimary, fontSize: 16, fontWeight: "600" },
  panel: { padding: spacing.lg, gap: spacing.md },
  card: { borderRadius: radius.lg, borderWidth: 1, padding: spacing.lg, gap: spacing.xs },
  success: { backgroundColor: colors.successSurface, borderColor: colors.success },
  warning: { backgroundColor: colors.warningSurface, borderColor: colors.warning },
  danger: { backgroundColor: colors.dangerSurface, borderColor: colors.danger },
  cardTitle: { fontSize: 18, fontWeight: "700", color: colors.text },
  name: { fontSize: 20, fontWeight: "700", color: colors.text },
  restriction: { color: colors.warning, fontSize: 14 },
});
