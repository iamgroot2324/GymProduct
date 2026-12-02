import { describeError, type RecommendationInput, type WorkoutRecommendation } from "@gymnexus/api-client";
import { useState } from "react";
import { StyleSheet, Switch, Text, View } from "react-native";

import { AiNotice } from "../../../src/ai/AiParts";
import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, Card, ChipPicker, EmptyState, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { spacing, typography } from "../../../src/theme";

type Goal = "auto" | "general_fitness" | "muscle_building" | "strength" | "weight_management" | "endurance";
type Level = "auto" | "beginner" | "intermediate" | "advanced";
type Minutes = "30" | "45" | "60" | "90";

/** Members: an explained, rule-based workout for today (no LLM, no paid API). */
export default function RecommendationScreen() {
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [goal, setGoal] = useState<Goal>("auto");
  const [level, setLevel] = useState<Level>("auto");
  const [minutes, setMinutes] = useState<Minutes>("45");
  const [pain, setPain] = useState(false);
  const [result, setResult] = useState<WorkoutRecommendation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!memberAccess) return <EmptyState title="No access" message="Recommendations are for member accounts." />;

  async function run() {
    if (!gymId) return;
    setBusy(true);
    const body: RecommendationInput = {
      goal: goal === "auto" ? null : goal,
      experience_level: level === "auto" ? null : level,
      minutes: Number(minutes),
      current_pain: pain,
    };
    try {
      setResult(await api.recommendations.mine(gymId, body));
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={error} />
      <Card>
        <ChipPicker<Goal> label="Goal" value={goal} onChange={setGoal} options={[
          { value: "auto", label: "From my plan" }, { value: "general_fitness", label: "General" },
          { value: "muscle_building", label: "Muscle" }, { value: "strength", label: "Strength" },
          { value: "weight_management", label: "Weight" }, { value: "endurance", label: "Endurance" },
        ]} />
        <ChipPicker<Level> label="Experience" value={level} onChange={setLevel} options={[
          { value: "auto", label: "From my plan" }, { value: "beginner", label: "Beginner" },
          { value: "intermediate", label: "Intermediate" }, { value: "advanced", label: "Advanced" },
        ]} />
        <ChipPicker<Minutes> label="Minutes" value={minutes} onChange={setMinutes}
          options={(["30", "45", "60", "90"] as const).map((m) => ({ value: m, label: `${m} min` }))} />
        <View style={styles.row}>
          <Text style={[typography.body, styles.flex]}>I currently have pain or an injury</Text>
          <Switch accessibilityLabel="I currently have pain or an injury" value={pain} onValueChange={setPain} />
        </View>
        <Button title="Recommend a workout" onPress={() => void run()} loading={busy} />
      </Card>
      {result ? (
        <>
          <AiNotice disclaimer={result.disclaimer} />
          <Badge label={result.personalized ? "Personalised" : "General"} tone={result.personalized ? "success" : "neutral"} />
          {result.safety_notes.map((n) => (
            <Text key={n} style={[typography.small, styles.warn]}>{n}</Text>
          ))}
          {result.warm_up ? <Text style={typography.body}>Warm-up: {result.warm_up}</Text> : null}
          <SectionTitle>{result.exercises.length ? `About ${result.estimated_minutes} minutes` : "No workout today"}</SectionTitle>
          {result.exercises.map((e) => (
            <Card key={e.exercise_id}>
              <Text style={typography.label}>{e.name}</Text>
              <Text style={typography.body}>
                {e.duration_minutes ? `${e.duration_minutes} min` : `${e.sets} × ${e.reps}`} · rest {e.rest_seconds}s
                {e.suggested_load_kg ? ` · ~${e.suggested_load_kg} kg` : ""}
              </Text>
              {e.substituted_for ? <Text style={typography.small}>Instead of {e.substituted_for}</Text> : null}
              {e.progression ? <Text style={typography.small}>{e.progression}</Text> : null}
              {e.reasons.map((r) => <Text key={r} style={typography.small}>• {r}</Text>)}
            </Card>
          ))}
          {result.cool_down ? <Text style={typography.body}>Cool-down: {result.cool_down}</Text> : null}
          <SectionTitle>Why</SectionTitle>
          {result.reasons.map((r) => <Text key={r} style={typography.small}>• {r}</Text>)}
          <Text style={typography.small}>Data used: {result.data_used.join(", ")}.</Text>
        </>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md, marginVertical: spacing.sm },
  flex: { flex: 1 },
  warn: { color: "#B45309" },
});
