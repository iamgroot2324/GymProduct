import {
  WORKOUT_STATUS_LABELS,
  describeError,
  type WorkoutProgress,
  type WorkoutSummary,
} from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text } from "react-native";

import { api } from "../../../../src/auth/session";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { useGym } from "../../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../../src/theme";

const TONE = { in_progress: "info", completed: "success", abandoned: "neutral" } as const;

/** A linked member's workout progress (trainers see only members assigned to them). */
export default function MemberProgressScreen() {
  const { memberId } = useLocalSearchParams<{ memberId: string }>();
  const { gymId, can } = useGym();
  const [progress, setProgress] = useState<WorkoutProgress | null>(null);
  const [history, setHistory] = useState<WorkoutSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId || !memberId) return;
    try {
      const [p, h] = await Promise.all([
        api.workouts.memberProgress(gymId, memberId),
        api.workouts.memberHistory(gymId, memberId, { limit: 20 }),
      ]);
      setProgress(p);
      setHistory(h.items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, memberId]);

  useFocusEffect(
    useCallback(() => {
      if (can("workouts:read")) void load();
    }, [load, can]),
  );

  if (!can("workouts:read")) return <EmptyState title="No access" message="Your role cannot view workout progress." />;
  if (!progress) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <ErrorBanner message={error} />
      <Card>
        <Field label="This week" value={progress.weekly_target ? `${progress.current_week_completed} of ${progress.weekly_target}` : String(progress.current_week_completed)} />
        <Field label="Last 30 days" value={`${progress.completed_last_30_days} completed, ${progress.abandoned_last_30_days} abandoned`} />
        <Field label="All time" value={String(progress.completed_total)} />
      </Card>
      <SectionTitle>Personal records</SectionTitle>
      {progress.personal_records.length === 0 ? <Text style={typography.small}>No completed workouts yet.</Text> : null}
      {progress.personal_records.map((r) => (
        <Card key={r.exercise.id}>
          <Text style={styles.name}>{r.exercise.name}</Text>
          {r.heaviest_kg ? <Field label="Heaviest" value={`${Number(r.heaviest_kg)} kg × ${r.heaviest_reps}`} /> : null}
          {r.most_reps ? <Field label="Most reps" value={String(r.most_reps)} /> : null}
          {r.longest_seconds ? <Field label="Longest" value={`${r.longest_seconds} s`} /> : null}
        </Card>
      ))}
      <SectionTitle>Recent workouts</SectionTitle>
      {history.length === 0 ? <Text style={typography.small}>No workouts yet.</Text> : null}
      {history.map((w) => (
        <Card key={w.id}>
          <Text style={styles.name}>
            {w.workout_date} · {w.day_title}
          </Text>
          <Text style={typography.small}>
            {w.totals.exercises_completed}/{w.totals.exercises_total} exercises · {w.totals.sets_recorded} sets
          </Text>
          <Badge label={WORKOUT_STATUS_LABELS[w.status]} tone={TONE[w.status]} />
        </Card>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
});
