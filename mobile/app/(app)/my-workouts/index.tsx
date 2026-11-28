import {
  ASSIGNMENT_KIND_LABELS,
  ASSIGNMENT_STATUS_LABELS,
  describeError,
  type MyAssignment,
  type WorkoutSession,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, EmptyState, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, radius, spacing, typography } from "../../../src/theme";

const TONE = { active: "success", paused: "warning", ended: "neutral" } as const;

/** The signed-in member's current and previous workout assignments. */
export default function MyWorkoutsScreen() {
  const router = useRouter();
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [items, setItems] = useState<MyAssignment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [inProgress, setInProgress] = useState<WorkoutSession | null>(null);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const [page, running] = await Promise.all([
        api.workoutAssignments.mine(gymId, { limit: 100 }),
        api.workouts.current(gymId),
      ]);
      setItems(page.items);
      setInProgress(running ?? null);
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

  if (!memberAccess) {
    return <EmptyState title="No access" message="Workout plans are available to member accounts." />;
  }
  if (!items) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const current = items.filter((a) => a.status !== "ended");
  const previous = items.filter((a) => a.status === "ended");

  const row = (a: MyAssignment) => (
    <Pressable
      key={a.id}
      accessibilityRole="button"
      accessibilityLabel={`${a.plan_name}, ${ASSIGNMENT_STATUS_LABELS[a.status]}`}
      onPress={() => router.push(`/my-workouts/${a.id}`)}
      style={({ pressed }) => [styles.row, pressed && styles.pressed]}
    >
      <Text style={styles.name}>{a.plan_name}</Text>
      <Text style={typography.small}>
        Assigned {new Date(a.assigned_at).toLocaleDateString()} · {a.start_date} to {a.end_date}
      </Text>
      <Text style={typography.small}>
        {a.trainer_name ? `Trainer: ${a.trainer_name}` : "No trainer"} · {ASSIGNMENT_KIND_LABELS[a.kind]}
      </Text>
      <View style={styles.badges}>
        <Badge label={ASSIGNMENT_STATUS_LABELS[a.status]} tone={TONE[a.status]} />
        <Badge label={`Version ${a.version}`} />
      </View>
    </Pressable>
  );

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
      <ErrorBanner message={error} />
      {inProgress ? (
        <Button
          title={`Continue workout: ${inProgress.day_title}`}
          onPress={() => router.push(`/workouts/${inProgress.id}`)}
        />
      ) : null}
      <View style={styles.links}>
        <Button title="Workout history" variant="secondary" onPress={() => router.push("/workouts/history")} />
        <Button title="My progress" variant="secondary" onPress={() => router.push("/workouts/progress")} />
      </View>
      <SectionTitle>Current</SectionTitle>
      {current.length === 0 ? <Text style={typography.small}>You have no active workout plan.</Text> : current.map(row)}
      <SectionTitle>Previous</SectionTitle>
      {previous.length === 0 ? <Text style={typography.small}>No previous plans.</Text> : previous.map(row)}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  links: { gap: spacing.sm },
  row: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
    gap: 2,
  },
  pressed: { backgroundColor: colors.background },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  badges: { flexDirection: "row", gap: spacing.xs, marginTop: spacing.xs, flexWrap: "wrap" },
});
