import {
  BOOKING_STATE_LABELS,
  describeError,
  formatInGymTime,
  type TrainingSessionDetail,
} from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Alert, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { TextField } from "../../../src/components/TextField";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { BOOKING_TONE } from "../../../src/sessions/tones";
import { colors, spacing, typography } from "../../../src/theme";

/** Staff session details: confirm, record attendance or a no-show, cancel with a reason. */
export default function SessionScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const { gymId, can, activeMembership } = useGym();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const [session, setSession] = useState<TrainingSessionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");

  const load = useCallback(async () => {
    if (!gymId || !sessionId) return;
    try {
      setSession(await api.trainingSessions.get(gymId, sessionId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    }
  }, [gymId, sessionId]);

  useFocusEffect(
    useCallback(() => {
      if (can("sessions:read")) void load();
    }, [load, can]),
  );

  if (!can("sessions:read")) return <EmptyState title="No access" message="Your role cannot view training sessions." />;
  if (!session) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  const s = session;
  const started = new Date(s.starts_at) <= new Date();
  const open = s.can_manage && s.status === "scheduled";

  async function run(action: () => Promise<TrainingSessionDetail>) {
    setBusy(true);
    setError(null);
    try {
      setSession(await action());
      setCancelling(false);
      setReason("");
    } catch (actionError) {
      setError(describeError(actionError));
    } finally {
      setBusy(false);
    }
  }

  function confirmOutcome(kind: "complete" | "no-show") {
    if (!gymId) return;
    Alert.alert(
      kind === "complete" ? "Mark as attended?" : "Record a no-show?",
      kind === "complete" ? "The session will be marked as completed." : "The member will be notified that they missed it.",
      [
        { text: "Back", style: "cancel" },
        {
          text: kind === "complete" ? "Mark attended" : "Record no-show",
          style: kind === "complete" ? "default" : "destructive",
          onPress: () => void run(() => (kind === "complete"
            ? api.trainingSessions.complete(gymId, s.id)
            : api.trainingSessions.noShow(gymId, s.id))),
        },
      ],
    );
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={error} />
      <Text style={typography.title}>{s.member.full_name}</Text>
      <View style={styles.row}>
        <Badge label={BOOKING_STATE_LABELS[s.booking_state]} tone={BOOKING_TONE[s.booking_state]} />
        {s.outside_availability ? <Badge label="Availability override" tone="warning" /> : null}
      </View>
      <Card>
        <Field label="When" value={`${formatInGymTime(s.starts_at, tz)} – ${formatInGymTime(s.ends_at, tz, { timeOnly: true })}`} />
        <Field label="Duration" value={`${s.duration_minutes} minutes`} />
        <Field label="Trainer" value={s.trainer.full_name} />
        <Field label="Member code" value={s.member.member_code} />
        {s.notes ? <Field label="Notes" value={s.notes} /> : null}
        {s.override_reason ? <Field label="Override reason" value={s.override_reason} /> : null}
        {s.cancel_reason ? <Field label="Cancellation reason" value={s.cancel_reason} /> : null}
      </Card>

      {open ? (
        <View style={styles.actions}>
          {s.booking_state === "pending_confirmation" ? (
            <Button title="Confirm booking" loading={busy} onPress={() => void run(() => api.trainingSessions.confirm(gymId ?? "", s.id))} />
          ) : null}
          {started ? <Button title="Mark attended" disabled={busy} onPress={() => confirmOutcome("complete")} /> : null}
          {started ? <Button title="Record no-show" variant="secondary" disabled={busy} onPress={() => confirmOutcome("no-show")} /> : null}
          {!cancelling ? (
            <Button title="Cancel session" variant="secondary" disabled={busy} onPress={() => setCancelling(true)} />
          ) : (
            <Card>
              <TextField label="Cancellation reason (required)" value={reason} onChangeText={setReason} maxLength={300} />
              <Button
                title="Cancel session"
                loading={busy}
                disabled={reason.trim().length < 3}
                onPress={() => void run(() => api.trainingSessions.cancel(gymId ?? "", s.id, reason.trim()))}
              />
              <Button title="Keep session" variant="secondary" onPress={() => setCancelling(false)} />
            </Card>
          )}
          <Text style={typography.small}>Rescheduling is available in the web dashboard.</Text>
        </View>
      ) : null}

      <SectionTitle>History</SectionTitle>
      <Card>
        {s.history.map((e) => (
          <View key={e.id} style={styles.event}>
            <Text style={styles.eventTitle}>
              {e.action.replace("_", "-")}
              {e.reason ? ` · ${e.reason}` : ""}
            </Text>
            <Text style={typography.small}>
              {formatInGymTime(e.occurred_at, tz)}
              {e.actor_name ? ` by ${e.actor_name}` : ""}
            </Text>
          </View>
        ))}
      </Card>
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  actions: { gap: spacing.sm },
  event: { gap: 2, paddingVertical: spacing.xs },
  eventTitle: { fontSize: 15, color: colors.text, textTransform: "capitalize" },
});
