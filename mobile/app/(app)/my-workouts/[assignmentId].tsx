import {
  ASSIGNMENT_STATUS_LABELS,
  DIFFICULTY_LABELS,
  WORKOUT_GOAL_LABELS,
  describeError,
  prescription,
  type MyAssignmentDetail,
} from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, spacing, typography } from "../../../src/theme";

/** One of the member's assignments with the exact plan version they were given. */
export default function MyWorkoutScreen() {
  const { assignmentId } = useLocalSearchParams<{ assignmentId: string }>();
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [detail, setDetail] = useState<MyAssignmentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [starting, setStarting] = useState<number | null>(null);
  const router = useRouter();

  async function start(dayNumber: number) {
    if (!gymId || !assignmentId) return;
    setStarting(dayNumber);
    setError(null);
    try {
      const session = await api.workouts.start(gymId, assignmentId, dayNumber);
      router.push(`/workouts/${session.id}`);
    } catch (startError) {
      setError(describeError(startError));
    } finally {
      setStarting(null);
    }
  }

  const load = useCallback(async () => {
    if (!gymId || !assignmentId) return;
    try {
      setDetail(await api.workoutAssignments.myDetail(gymId, assignmentId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, assignmentId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!memberAccess) {
    return <EmptyState title="No access" message="Workout plans are available to member accounts." />;
  }
  if (!detail) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const content = detail.plan_version.content;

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
      <Text style={typography.title}>{detail.plan_name}</Text>
      <View style={styles.badges}>
        <Badge label={ASSIGNMENT_STATUS_LABELS[detail.status]} tone={detail.status === "active" ? "success" : "neutral"} />
        <Badge label={`Version ${detail.version}`} />
        <Badge label={WORKOUT_GOAL_LABELS[content.goal]} tone="info" />
        <Badge label={DIFFICULTY_LABELS[content.difficulty]} />
      </View>
      {content.disclaimer ? (
        <Card>
          <Text style={styles.body}>{content.disclaimer}</Text>
        </Card>
      ) : null}
      <Card>
        <Field label="Trainer" value={detail.trainer_name ?? "None"} />
        <Field label="Period" value={`${detail.start_date} to ${detail.end_date}`} />
        <Field label="Assigned" value={new Date(detail.assigned_at).toLocaleDateString()} />
        {detail.instructions ? <Field label="Instructions for you" value={detail.instructions} /> : null}
        {content.trainer_notes ? <Field label="Trainer notes" value={content.trainer_notes} /> : null}
      </Card>
      {content.days.map((day) => (
        <View key={day.key} style={styles.day}>
          <SectionTitle>
            Day {day.day_number} · {day.title}
          </SectionTitle>
          <Card>
            {day.notes ? <Text style={styles.notes}>{day.notes}</Text> : null}
            {day.is_rest_day ? <Text style={typography.small}>Rest / recovery day</Text> : null}
            {!day.is_rest_day && detail.status === "active" ? (
              <Button
                title="Start this workout"
                loading={starting === day.day_number}
                disabled={starting !== null}
                onPress={() => void start(day.day_number)}
              />
            ) : null}
            {day.items.map((item) => (
              <View key={item.key} style={styles.item}>
                <Text style={styles.name}>
                  {item.position}. {item.exercise.name}
                </Text>
                <Text style={typography.small}>{prescription(item)}</Text>
                {item.notes ? <Text style={styles.notes}>{item.notes}</Text> : null}
              </View>
            ))}
          </Card>
        </View>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  body: { fontSize: 14, color: colors.text, lineHeight: 20 },
  day: { gap: spacing.xs },
  item: { gap: 2, paddingVertical: spacing.xs },
  name: { fontSize: 15, fontWeight: "600", color: colors.text },
  notes: { fontSize: 14, color: colors.textMuted },
});
