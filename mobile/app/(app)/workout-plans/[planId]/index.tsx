import { DIFFICULTY_LABELS, WORKOUT_GOAL_LABELS } from "@gymnexus/api-client";
import { useLocalSearchParams, useRouter } from "expo-router";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { useGym } from "../../../../src/gym/GymProvider";
import { usePlan } from "../../../../src/plans/usePlan";
import { colors, radius, spacing, typography } from "../../../../src/theme";

export default function PlanScreen() {
  const { planId } = useLocalSearchParams<{ planId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const { plan, shown, error, refreshing, refresh } = usePlan(gymId, planId);

  if (!can("workouts:read")) return <EmptyState title="No access" message="Your role cannot view workout plans." />;
  if (!plan || !shown) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const isDraftView = !plan.published;

  return (
    <Screen edges={["bottom"]} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
      <ErrorBanner message={error} />
      <Text style={typography.title}>{shown.name}</Text>
      <View style={styles.badges}>
        <Badge label={isDraftView ? "Draft (not published)" : `Published v${plan.current_version}`} tone={isDraftView ? "warning" : "success"} />
        <Badge label={WORKOUT_GOAL_LABELS[shown.goal]} tone="info" />
        <Badge label={DIFFICULTY_LABELS[shown.difficulty]} />
      </View>
      {shown.disclaimer ? (
        <Card>
          <Text style={styles.disclaimer}>{shown.disclaimer}</Text>
        </Card>
      ) : null}
      <Card>
        <Field label="Duration" value={`${shown.duration_weeks} weeks`} />
        <Field label="Training days per week" value={String(shown.days_per_week)} />
        <Field label="Owner" value={plan.owner_trainer?.full_name ?? "Gym plan"} />
        {shown.description ? <Text style={styles.body}>{shown.description}</Text> : null}
        {shown.trainer_notes ? <Field label="Trainer notes" value={shown.trainer_notes} /> : null}
      </Card>
      <SectionTitle>Workout days</SectionTitle>
      {shown.days.length === 0 ? <Text style={typography.small}>No days yet.</Text> : null}
      {shown.days.map((day) => (
        <Pressable
          key={day.key}
          accessibilityRole="button"
          accessibilityLabel={`Day ${day.day_number}, ${day.title}`}
          disabled={day.is_rest_day}
          onPress={() => router.push(`/workout-plans/${plan.id}/day/${day.day_number}`)}
          style={({ pressed }) => [styles.day, pressed && styles.pressed]}
        >
          <Text style={styles.dayTitle}>
            Day {day.day_number} · {day.title}
          </Text>
          <Text style={typography.small}>
            {day.is_rest_day ? "Rest / recovery" : `${day.items.length} exercise(s)`}
          </Text>
        </Pressable>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  body: { fontSize: 15, color: colors.text, lineHeight: 22 },
  disclaimer: { fontSize: 14, color: colors.text, lineHeight: 20 },
  day: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
    gap: 2,
  },
  pressed: { backgroundColor: colors.background },
  dayTitle: { fontSize: 16, fontWeight: "600", color: colors.text },
});
