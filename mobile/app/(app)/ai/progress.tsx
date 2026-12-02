import { describeError, type ForecastMetric, type ProgressPrediction } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { AiNotice } from "../../../src/ai/AiParts";
import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Badge, Card, EmptyState, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, spacing, typography } from "../../../src/theme";

const TONES = { low: "warning", medium: "info", high: "success" } as const;

/** The member's own progress estimates, with the uncertainty range for every forecast. */
export default function ProgressPredictionScreen() {
  const { gymId } = useGym();
  const memberAccess = useMemberAccess();
  const [prediction, setPrediction] = useState<ProgressPrediction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setPrediction(await api.progress.mine(gymId, 4));
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setRefreshing(false);
    }
  }, [gymId]);

  useFocusEffect(useCallback(() => { if (memberAccess) void load(); }, [load, memberAccess]));

  if (!memberAccess) return <EmptyState title="No access" message="Predictions are for member accounts." />;
  if (!prediction) {
    return error ? (
      <Screen edges={["bottom"]}><ErrorBanner message={error} /></Screen>
    ) : (
      <ActivityIndicator style={styles.spinner} color={colors.primary} />
    );
  }
  const p = prediction;
  const metrics = [p.consistency, p.volume, ...p.strength].filter((m): m is ForecastMetric => m !== null);

  return (
    <Screen edges={["bottom"]} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}>
      <ErrorBanner message={error} />
      <AiNotice disclaimer={p.disclaimer} />
      {p.safety_notes.map((n) => <Text key={n} style={typography.small}>{n}</Text>)}
      {p.insufficient.length ? (
        <Card>
          <Text style={typography.label}>Not enough data yet</Text>
          {p.insufficient.map((i) => <Text key={i} style={typography.small}>• {i}</Text>)}
        </Card>
      ) : null}
      {metrics.length === 0 ? <EmptyState title="No predictions yet" message="Keep logging workouts." /> : null}
      {metrics.map((m) => (
        <View key={m.key}>
          <SectionTitle>{m.name}</SectionTitle>
          <Card>
            <View style={styles.badges}>
              <Badge label={`${m.confidence} confidence`} tone={TONES[m.confidence]} />
              <Badge label={m.model === "linear_trend" ? "Trend" : "No change (baseline)"} />
            </View>
            <Text style={typography.small}>
              Latest recorded: {m.history[m.history.length - 1]?.value ?? "—"} {m.unit}
            </Text>
            {m.forecast.map((f) => (
              <Text key={f.period} style={typography.body}>
                {f.period}: about {f.value} {m.unit} (range {f.low}–{f.high})
              </Text>
            ))}
            <Text style={typography.small}>{m.range_method}</Text>
            <Text style={typography.small}>{m.supporting_data}</Text>
            {m.explanation.map((e) => <Text key={e} style={typography.small}>• {e}</Text>)}
          </Card>
        </View>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xxl },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginBottom: spacing.sm },
});
