import {
  BOOKING_STATE_LABELS,
  describeError,
  formatInGymTime,
  type TrainingSession,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from "react-native";

import { api } from "../../src/auth/session";
import { Button } from "../../src/components/Button";
import { ErrorBanner } from "../../src/components/ErrorBanner";
import { Screen } from "../../src/components/Screen";
import { Badge, Card, EmptyState } from "../../src/components/ui";
import { useGym } from "../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../src/theme";
import { BOOKING_TONE } from "../../src/sessions/tones";

/** Upcoming sessions (trainers: their own). Pending member bookings can be confirmed here. */
export default function ScheduleScreen() {
  const router = useRouter();
  const { gymId, can, activeMembership } = useGym();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const [items, setItems] = useState<TrainingSession[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setItems(
        (
          await api.trainingSessions.list(gymId, {
            when: "upcoming",
            limit: 100,
          })
        ).items,
      );
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      if (can("sessions:read")) void load();
    }, [load, can]),
  );

  if (!can("sessions:read"))
    return (
      <EmptyState
        title="No access"
        message="Your role cannot view the schedule."
      />
    );

  async function confirm(session: TrainingSession) {
    if (!gymId) return;
    try {
      await api.trainingSessions.confirm(gymId, session.id);
      await load();
    } catch (confirmError) {
      setError(describeError(confirmError));
    }
  }

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={() => {
            setRefreshing(true);
            void load();
          }}
        />
      }
    >
      <Text style={typography.small}>Times in {tz}</Text>
      <ErrorBanner message={error} />
      {items === null ? <ActivityIndicator color={colors.primary} /> : null}
      {items?.length === 0 ? <EmptyState title="No upcoming sessions" /> : null}
      {items?.map((s) => (
        <Card key={s.id}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`Session with ${s.member.full_name}, ${formatInGymTime(s.starts_at, tz)}. Open details`}
            onPress={() => router.push(`/session/${s.id}`)}
          >
            <Text style={styles.name}>
              {formatInGymTime(s.starts_at, tz)} –{" "}
              {formatInGymTime(s.ends_at, tz, { timeOnly: true })}
            </Text>
            <Text style={typography.small}>
              {s.member.full_name} ({s.member.member_code}) ·{" "}
              {s.trainer.full_name}
            </Text>
            <View style={styles.row}>
              <Badge
                label={BOOKING_STATE_LABELS[s.booking_state]}
                tone={BOOKING_TONE[s.booking_state]}
              />
              {s.outside_availability ? (
                <Badge label="Override" tone="warning" />
              ) : null}
            </View>
          </Pressable>
          {s.can_manage && s.booking_state === "pending_confirmation" ? (
            <Button title="Confirm" onPress={() => void confirm(s)} />
          ) : null}
        </Card>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  row: { flexDirection: "row", gap: spacing.xs, marginVertical: spacing.xs },
});
