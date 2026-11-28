import { WORKOUT_STATUS_LABELS, describeError, type WorkoutSummary } from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, radius, spacing, typography } from "../../../src/theme";

const TONE = { in_progress: "info", completed: "success", abandoned: "neutral" } as const;

export default function WorkoutHistoryScreen() {
  const router = useRouter();
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [items, setItems] = useState<WorkoutSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setItems((await api.workouts.history(gymId, { limit: 100 })).items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      if (memberAccess) void load();
    }, [load, memberAccess]),
  );

  if (!memberAccess) return <EmptyState title="No access" message="Workouts are for member accounts." />;
  if (!items) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <ErrorBanner message={error} />
      {items.length === 0 ? <EmptyState title="No workouts yet" message="Start a workout from your plan." /> : null}
      {items.map((w) => (
        <Pressable
          key={w.id}
          accessibilityRole="button"
          accessibilityLabel={`${w.workout_date}, ${w.day_title}, ${WORKOUT_STATUS_LABELS[w.status]}`}
          onPress={() => router.push(`/workouts/${w.id}`)}
          style={({ pressed }) => [styles.row, pressed && styles.pressed]}
        >
          <Text style={styles.name}>
            {w.workout_date} · {w.day_title}
          </Text>
          <Text style={typography.small}>
            {w.plan_name} · {w.totals.exercises_completed}/{w.totals.exercises_total} exercises · {w.totals.sets_recorded} sets
          </Text>
          <View style={styles.badges}>
            <Badge label={WORKOUT_STATUS_LABELS[w.status]} tone={TONE[w.status]} />
          </View>
        </Pressable>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  row: { backgroundColor: colors.surface, borderColor: colors.border, borderWidth: 1, borderRadius: radius.lg, padding: spacing.md, gap: 2 },
  pressed: { backgroundColor: colors.background },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  badges: { flexDirection: "row", gap: spacing.xs, marginTop: spacing.xs },
});
