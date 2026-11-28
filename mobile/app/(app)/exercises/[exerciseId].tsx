import {
  DIFFICULTY_LABELS,
  EXERCISE_CATEGORY_LABELS,
  EXERCISE_TYPE_LABELS,
  describeError,
  exerciseRecommendation,
  isSafeMediaUrl,
  type Exercise,
} from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Linking, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { DIFFICULTY_TONE } from "../../../src/exercises/tones";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../src/theme";

export default function ExerciseScreen() {
  const { exerciseId } = useLocalSearchParams<{ exerciseId: string }>();
  const { gymId, can } = useGym();
  const [exercise, setExercise] = useState<Exercise | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId || !exerciseId) return;
    try {
      setExercise(await api.exercises.get(gymId, exerciseId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, exerciseId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!can("exercises:read")) {
    return <EmptyState title="No access" message="Your role cannot view the exercise library." />;
  }
  if (!exercise) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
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
      <ErrorBanner message={error} />
      <Text style={typography.title}>{exercise.name}</Text>
      <View style={styles.badges}>
        <Badge label={EXERCISE_CATEGORY_LABELS[exercise.category]} />
        <Badge label={EXERCISE_TYPE_LABELS[exercise.exercise_type]} />
        <Badge label={DIFFICULTY_LABELS[exercise.difficulty]} tone={DIFFICULTY_TONE[exercise.difficulty]} />
        {!exercise.is_active ? <Badge label="Archived" tone="warning" /> : null}
      </View>
      <Card>
        {exercise.description ? <Text style={styles.body}>{exercise.description}</Text> : null}
        <Field label="Recommended" value={exerciseRecommendation(exercise)} />
        <Field label="Target muscles" value={exercise.target_muscles.join(", ") || null} />
        <Field label="Equipment" value={exercise.equipment.join(", ") || "None"} />
        <Field label="Library" value={exercise.source === "system" ? "Shared GymNexus exercise" : "Our gym"} />
      </Card>
      <SectionTitle>Instructions</SectionTitle>
      <Card>
        {exercise.instructions.length === 0 ? (
          <Text style={typography.small}>No instructions yet.</Text>
        ) : (
          exercise.instructions.map((step, index) => (
            <Text key={index} style={styles.body}>
              {index + 1}. {step}
            </Text>
          ))
        )}
      </Card>
      {exercise.media_url && isSafeMediaUrl(exercise.media_url) ? (
        <Button
          title="Open image or video"
          variant="secondary"
          onPress={() => void Linking.openURL(exercise.media_url ?? "")}
        />
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  body: { fontSize: 15, color: colors.text, lineHeight: 22 },
});
