import { describeError, type WorkoutProgress } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, spacing, typography } from "../../../src/theme";

/** Basic progress: workouts completed, weekly consistency and personal records. */
export default function ProgressScreen() {
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [progress, setProgress] = useState<WorkoutProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setProgress(await api.workouts.progress(gymId));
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

  if (!memberAccess) return <EmptyState title="No access" message="Progress is for member accounts." />;
  if (!progress) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  const p = progress;
  const max = Math.max(1, p.weekly_target ?? 0, ...p.weekly.map((w) => w.completed));

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <ErrorBanner message={error} />
      <Card>
        <Field label="This week" value={p.weekly_target ? `${p.current_week_completed} of ${p.weekly_target} planned` : String(p.current_week_completed)} />
        <Field label="Last 7 days" value={String(p.completed_last_7_days)} />
        <Field label="Last 30 days" value={`${p.completed_last_30_days} completed, ${p.abandoned_last_30_days} abandoned`} />
        <Field label="All time" value={String(p.completed_total)} />
      </Card>
      <SectionTitle>Last 8 weeks</SectionTitle>
      <Card>
        <View style={styles.chart} accessibilityLabel="Completed workouts per week">
          {p.weekly.map((w) => (
            <View key={w.week_start} style={styles.barCol}>
              <Text style={typography.small}>{w.completed}</Text>
              <View style={[styles.bar, { height: Math.max(w.completed ? 4 : 0, (w.completed / max) * 100) }]} />
            </View>
          ))}
        </View>
      </Card>
      <SectionTitle>Personal records</SectionTitle>
      {p.personal_records.length === 0 ? <Text style={typography.small}>Complete a workout to see your records.</Text> : null}
      {p.personal_records.map((r) => (
        <Card key={r.exercise.id}>
          <Text style={styles.name}>{r.exercise.name}</Text>
          {r.heaviest_kg ? <Field label="Heaviest" value={`${Number(r.heaviest_kg)} kg × ${r.heaviest_reps} (${r.heaviest_on})`} /> : null}
          {r.most_reps ? <Field label="Most reps" value={`${r.most_reps} (${r.most_reps_on})`} /> : null}
          {r.longest_seconds ? <Field label="Longest" value={`${r.longest_seconds} s (${r.longest_on})`} /> : null}
        </Card>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  chart: { flexDirection: "row", alignItems: "flex-end", height: 130, gap: spacing.xs },
  barCol: { flex: 1, alignItems: "center", justifyContent: "flex-end", gap: 2 },
  bar: { width: "100%", backgroundColor: colors.primary, borderTopLeftRadius: 4, borderTopRightRadius: 4 },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
});
