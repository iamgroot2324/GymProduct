import {
  BOOKING_STATE_LABELS,
  describeError,
  formatInGymTime,
  type MySession,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { TextField } from "../../../src/components/TextField";
import { Badge, Card, ChipPicker, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { BOOKING_TONE } from "../../../src/sessions/tones";
import { colors, spacing, typography } from "../../../src/theme";

type When = "upcoming" | "past";

/** The member's personal-training sessions: status, reschedule or cancel (up to 2 hours before). */
export default function MySessionsScreen() {
  const router = useRouter();
  const { gymId, activeMembership } = useGym();
  const memberAccess = useMemberAccess();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const [when, setWhen] = useState<When>("upcoming");
  const [items, setItems] = useState<MySession[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [moving, setMoving] = useState<string | null>(null);
  const [slots, setSlots] = useState<{ starts_at: string }[] | null>(null);
  const [slot, setSlot] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setItems((await api.trainingSessions.mine(gymId, { when, limit: 50 })).items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, when]);

  useFocusEffect(
    useCallback(() => {
      if (memberAccess) void load();
    }, [load, memberAccess]),
  );

  if (!memberAccess) return <EmptyState title="No access" message="Booking is for member accounts." />;

  async function cancel(session: MySession) {
    if (!gymId || reason.trim().length < 3) return;
    setBusy(true);
    try {
      await api.trainingSessions.myCancel(gymId, session.id, reason.trim());
      setCancelling(null);
      setReason("");
      await load();
    } catch (cancelError) {
      setError(describeError(cancelError));
    } finally {
      setBusy(false);
    }
  }

  async function startMove(session: MySession) {
    if (!gymId) return;
    setCancelling(null);
    setMoving(session.id);
    setSlot(null);
    setSlots(null);
    try {
      const result = await api.trainingSessions.slots(gymId, {
        trainer_id: session.trainer_id,
        duration_minutes: session.duration_minutes,
        step_minutes: 30,
      });
      setSlots(result.slots);
    } catch (slotError) {
      setError(describeError(slotError));
      setMoving(null);
    }
  }

  async function move(session: MySession) {
    if (!gymId || !slot) return;
    setBusy(true);
    try {
      await api.trainingSessions.myReschedule(gymId, session.id, {
        starts_at: slot,
        duration_minutes: session.duration_minutes,
      });
      setMoving(null);
      await load();
    } catch (moveError) {
      setError(describeError(moveError));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <Button title="Book a session" onPress={() => router.push("/sessions/book")} />
      <ChipPicker
        options={[{ value: "upcoming", label: "Upcoming" }, { value: "past", label: "Previous" }]}
        value={when}
        onChange={(value) => { setItems(null); setWhen(value); }}
      />
      <ErrorBanner message={error} />
      {items === null ? <ActivityIndicator color={colors.primary} /> : null}
      {items?.length === 0 ? <Text style={typography.small}>No sessions.</Text> : null}
      {items?.map((s) => (
        <Card key={s.id}>
          <Text style={styles.name}>{formatInGymTime(s.starts_at, tz)}</Text>
          <Text style={typography.small}>
            {s.duration_minutes} min with {s.trainer_name}
          </Text>
          <View style={styles.row}>
            <Badge label={BOOKING_STATE_LABELS[s.booking_state]} tone={BOOKING_TONE[s.booking_state]} />
          </View>
          {s.cancel_reason ? <Text style={typography.small}>Cancelled: {s.cancel_reason}</Text> : null}
          {s.can_change && cancelling !== s.id && moving !== s.id ? (
            <View style={styles.cancel}>
              <Button title="Reschedule" variant="secondary" onPress={() => void startMove(s)} />
              <Button title="Cancel" variant="secondary" onPress={() => { setMoving(null); setCancelling(s.id); setReason(""); }} />
            </View>
          ) : null}
          {moving === s.id ? (
            <View style={styles.cancel}>
              <Text style={typography.small}>Choose a new time ({tz}). Your trainer confirms it again.</Text>
              {slots === null ? <ActivityIndicator color={colors.primary} /> : null}
              {slots?.length === 0 ? <Text style={typography.small}>No free times in the next two weeks.</Text> : null}
              {slots && slots.length > 0 ? (
                <ChipPicker
                  options={slots.slice(0, 30).map((x) => ({ value: x.starts_at, label: formatInGymTime(x.starts_at, tz) }))}
                  value={slot}
                  onChange={setSlot}
                />
              ) : null}
              <Button title="Move session" loading={busy} disabled={!slot} onPress={() => void move(s)} />
              <Button title="Keep current time" variant="secondary" onPress={() => setMoving(null)} />
            </View>
          ) : null}
          {cancelling === s.id ? (
            <View style={styles.cancel}>
              <TextField label="Reason for cancelling" value={reason} onChangeText={setReason} maxLength={300} />
              <Button title="Cancel session" loading={busy} disabled={reason.trim().length < 3} onPress={() => void cancel(s)} />
              <Button title="Keep session" variant="secondary" onPress={() => setCancelling(null)} />
            </View>
          ) : null}
        </Card>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  row: { flexDirection: "row", gap: spacing.xs, marginVertical: spacing.xs },
  cancel: { gap: spacing.sm },
});
