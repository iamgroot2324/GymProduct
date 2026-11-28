import { prescription } from "@gymnexus/api-client";
import { useLocalSearchParams, useRouter } from "expo-router";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text } from "react-native";

import { ErrorBanner } from "../../../../../src/components/ErrorBanner";
import { Screen } from "../../../../../src/components/Screen";
import { Badge, Card, EmptyState } from "../../../../../src/components/ui";
import { useGym } from "../../../../../src/gym/GymProvider";
import { usePlan } from "../../../../../src/plans/usePlan";
import { colors, radius, spacing, typography } from "../../../../../src/theme";

/** One workout day: its exercises in order with sets, reps, load, rest and instructions. */
export default function PlanDayScreen() {
  const { planId, dayNumber } = useLocalSearchParams<{ planId: string; dayNumber: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const { shown, error, refreshing, refresh } = usePlan(gymId, planId);

  if (!can("workouts:read")) return <EmptyState title="No access" message="Your role cannot view workout plans." />;
  if (!shown) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const day = shown.days.find((d) => d.day_number === Number(dayNumber));
  if (!day) return <EmptyState title="Day not found" message="This plan has no such day." />;

  return (
    <Screen edges={["bottom"]} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
      <Text style={typography.title}>
        Day {day.day_number} · {day.title}
      </Text>
      {day.notes ? (
        <Card>
          <Text style={styles.body}>{day.notes}</Text>
        </Card>
      ) : null}
      {day.items.map((item) => (
        <Pressable
          key={item.key}
          accessibilityRole="button"
          accessibilityLabel={`${item.exercise.name}, ${prescription(item)}`}
          onPress={() => router.push(`/exercises/${item.exercise.id}`)}
          style={({ pressed }) => [styles.item, pressed && styles.pressed]}
        >
          <Text style={styles.name}>
            {item.position}. {item.exercise.name}
          </Text>
          <Text style={typography.small}>{prescription(item)}</Text>
          {item.notes ? <Text style={styles.notes}>{item.notes}</Text> : null}
          {item.exercise.is_active === false ? <Badge label="Archived exercise" tone="warning" /> : null}
        </Pressable>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  body: { fontSize: 15, color: colors.text, lineHeight: 22 },
  item: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
    gap: 4,
  },
  pressed: { backgroundColor: colors.background },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  notes: { fontSize: 14, color: colors.textMuted },
});
