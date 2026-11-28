import {
  WORKOUT_STATUS_LABELS,
  describeError,
  plannedSummary,
  setSummary,
  type WorkoutExercise,
  type WorkoutSession,
} from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Alert, StyleSheet, Text, TextInput, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { TextField } from "../../../src/components/TextField";
import { Badge, Card, EmptyState, Field } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, radius, spacing, typography } from "../../../src/theme";

type SetValues = { reps: number | null; weight_kg: string | null; duration_seconds: number | null };

/** Track a workout in progress (sets, done/skip, complete) or view a finished one. */
export default function WorkoutScreen() {
  const { workoutId } = useLocalSearchParams<{ workoutId: string }>();
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [session, setSession] = useState<WorkoutSession | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notes, setNotes] = useState("");

  const load = useCallback(async () => {
    if (!gymId || !workoutId) return;
    try {
      setSession(await api.workouts.get(gymId, workoutId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    }
  }, [gymId, workoutId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!memberAccess) return <EmptyState title="No access" message="Workouts are for member accounts." />;
  if (!session) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const s = session;
  const live = s.status === "in_progress";

  async function run(action: () => Promise<WorkoutSession>) {
    setBusy(true);
    setError(null);
    try {
      setSession(await action());
    } catch (actionError) {
      setError(describeError(actionError));
    } finally {
      setBusy(false);
    }
  }

  function confirmAbandon() {
    Alert.alert("Abandon workout?", "It stays in your history and you can start this day again.", [
      { text: "Keep going", style: "cancel" },
      { text: "Abandon", style: "destructive", onPress: () => void run(() => api.workouts.abandon(gymId ?? "", s.id)) },
    ]);
  }

  return (
    <Screen edges={["bottom"]}>
      <Text style={typography.title}>
        Day {s.day_number} · {s.day_title}
      </Text>
      <View style={styles.row}>
        <Badge label={WORKOUT_STATUS_LABELS[s.status]} tone={live ? "info" : s.status === "completed" ? "success" : "neutral"} />
        <Badge label={`${s.plan_name} v${s.plan_version}`} />
      </View>
      <ErrorBanner message={error} />
      {s.day_notes ? (
        <Card>
          <Text style={styles.muted}>{s.day_notes}</Text>
        </Card>
      ) : null}
      {!live ? (
        <Card>
          <Field label="Exercises done" value={`${s.totals.exercises_completed} of ${s.totals.exercises_total}`} />
          <Field label="Sets recorded" value={String(s.totals.sets_recorded)} />
          <Field label="Volume" value={`${Number(s.totals.total_volume_kg)} kg`} />
          {s.notes ? <Field label="Notes" value={s.notes} /> : null}
          <Text style={typography.small}>Finished workouts cannot be changed.</Text>
        </Card>
      ) : null}
      {s.exercises.map((exercise) => (
        <ExerciseBlock
          key={exercise.id}
          exercise={exercise}
          live={live}
          busy={busy}
          onSave={(n, values) => run(() => api.workouts.recordSet(gymId ?? "", s.id, exercise.id, n, values))}
          onDone={() => run(() => api.workouts.completeExercise(gymId ?? "", s.id, exercise.id))}
          onSkip={() => run(() => api.workouts.skipExercise(gymId ?? "", s.id, exercise.id))}
        />
      ))}
      {live ? (
        <Card>
          <TextField label="Notes (optional)" value={notes} onChangeText={setNotes} maxLength={2000} multiline />
          <Button title="Complete workout" loading={busy} onPress={() => void run(() => api.workouts.complete(gymId ?? "", s.id, notes))} />
          <Button title="Abandon" variant="secondary" disabled={busy} onPress={confirmAbandon} />
        </Card>
      ) : null}
    </Screen>
  );
}

function ExerciseBlock({ exercise, live, busy, onSave, onDone, onSkip }: {
  exercise: WorkoutExercise;
  live: boolean;
  busy: boolean;
  onSave: (setNumber: number, values: SetValues) => Promise<void>;
  onDone: () => Promise<void>;
  onSkip: () => Promise<void>;
}) {
  const [extra, setExtra] = useState(0);
  const recorded = new Map(exercise.sets.map((set) => [set.set_number, set]));
  const rows = Math.max(exercise.planned.sets, ...exercise.sets.map((set) => set.set_number), 0) + extra;
  const editable = live && exercise.status !== "skipped";
  return (
    <Card>
      <View style={styles.row}>
        <Text style={styles.name}>
          {exercise.position}. {exercise.exercise.name}
        </Text>
        {exercise.status ? (
          <Badge label={exercise.status === "completed" ? "Done" : "Skipped"} tone={exercise.status === "completed" ? "success" : "warning"} />
        ) : null}
      </View>
      <Text style={typography.small}>Planned: {plannedSummary(exercise.planned)}</Text>
      {exercise.planned.notes ? <Text style={styles.muted}>{exercise.planned.notes}</Text> : null}
      {Array.from({ length: rows }, (_, i) => i + 1).map((n) =>
        editable ? (
          <SetEditor key={n} n={n} initial={recorded.get(n)} busy={busy} onSave={(values) => onSave(n, values)} />
        ) : (
          <Text key={n} style={typography.small}>
            Set {n}: {recorded.get(n) ? setSummary(recorded.get(n)!) : "not recorded"}
          </Text>
        ),
      )}
      {editable ? (
        <View style={styles.actions}>
          {rows < 50 ? <Button title="Add set" variant="secondary" onPress={() => setExtra((x) => x + 1)} /> : null}
          {exercise.status !== "completed" ? <Button title="Mark done" loading={busy} onPress={() => void onDone()} /> : null}
          {!exercise.status ? <Button title="Skip" variant="secondary" disabled={busy} onPress={() => void onSkip()} /> : null}
        </View>
      ) : null}
    </Card>
  );
}

function SetEditor({ n, initial, busy, onSave }: {
  n: number;
  initial?: WorkoutExercise["sets"][number];
  busy: boolean;
  onSave: (values: SetValues) => Promise<void>;
}) {
  const [reps, setReps] = useState(initial?.reps?.toString() ?? "");
  const [weight, setWeight] = useState(initial?.weight_kg ?? "");
  const [seconds, setSeconds] = useState(initial?.duration_seconds?.toString() ?? "");
  const box = (value: string, onChange: (v: string) => void, label: string) => (
    <TextInput
      value={value}
      onChangeText={onChange}
      keyboardType="decimal-pad"
      placeholder={label}
      placeholderTextColor={colors.textMuted}
      accessibilityLabel={`Set ${n} ${label}`}
      style={styles.input}
    />
  );
  return (
    <View style={styles.setRow}>
      <Text style={styles.setLabel}>Set {n}</Text>
      {box(reps, setReps, "reps")}
      {box(weight, setWeight, "kg")}
      {box(seconds, setSeconds, "sec")}
      <Button
        title={initial ? "Update" : "Save"}
        variant="secondary"
        loading={busy}
        disabled={!reps && !weight && !seconds}
        onPress={() =>
          void onSave({
            reps: reps === "" ? null : Number.parseInt(reps, 10),
            weight_kg: weight === "" ? null : weight.replace(",", "."),
            duration_seconds: seconds === "" ? null : Number.parseInt(seconds, 10),
          })
        }
      />
    </View>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, alignItems: "center" },
  name: { fontSize: 16, fontWeight: "600", color: colors.text, flexShrink: 1 },
  muted: { fontSize: 14, color: colors.textMuted },
  actions: { gap: spacing.sm, marginTop: spacing.sm },
  setRow: { flexDirection: "row", alignItems: "center", gap: spacing.xs, flexWrap: "wrap" },
  setLabel: { width: 48, fontSize: 14, color: colors.text },
  input: {
    minWidth: 60,
    minHeight: 44,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: spacing.sm,
    color: colors.text,
    backgroundColor: colors.surface,
  },
});
