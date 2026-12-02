import { describeError, type AiConsent, type AiConsentInput } from "@gymnexus/api-client";
import { router, useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Alert, StyleSheet, Switch, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Card, EmptyState, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, spacing, typography } from "../../../src/theme";

/** AI hub: privacy consent and the AI features available on mobile. */
export default function AiHomeScreen() {
  const { gymId, can } = useGym();
  const memberAccess = useMemberAccess();
  const [consent, setConsent] = useState<AiConsent | null>(null);
  const [gymEnabled, setGymEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const [c, status] = await Promise.all([api.ai.consent(gymId), api.ai.status(gymId)]);
      setConsent(c);
      setGymEnabled(status.gym_enabled);
      setError(null);
    } catch (err) {
      setError(describeError(err));
    }
  }, [gymId]);

  useFocusEffect(useCallback(() => { if (can("ai:use")) void load(); }, [load, can]));

  if (!can("ai:use")) return <EmptyState title="No access" message="AI features are not available for your role." />;
  if (!consent) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;

  async function save(input: AiConsentInput) {
    if (!gymId) return;
    setSaving(true);
    try {
      setConsent(await api.ai.setConsent(gymId, input));
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  function toggle(key: "ai_enabled" | "personal_data_enabled" | "history_enabled", value: boolean) {
    if (!consent) return;
    const off = key === "ai_enabled" && !value;
    const next = {
      ai_enabled: key === "ai_enabled" ? value : consent.ai_enabled,
      personal_data_enabled: off ? false : key === "personal_data_enabled" ? value : consent.personal_data_enabled,
      history_enabled: off ? false : key === "history_enabled" ? value : consent.history_enabled,
    };
    if (key === "history_enabled" && !value) {
      Alert.alert("Turn off history?", "Your saved AI conversations will be deleted.", [
        { text: "Cancel", style: "cancel" },
        { text: "Turn off", style: "destructive", onPress: () => void save(next) },
      ]);
      return;
    }
    void save(next);
  }

  const rows = [
    ["ai_enabled", "Use AI features", "Required for any AI feature."],
    ["personal_data_enabled", "Use my fitness data", "Personalised answers, recommendations and predictions."],
    ["history_enabled", "Keep conversation history", `Otherwise chats are deleted after ${consent.temporary_retention_hours} hours.`],
  ] as const;

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={error} />
      {!gymEnabled ? <ErrorBanner message="AI features are turned off for this gym." /> : null}
      <SectionTitle>Your AI privacy</SectionTitle>
      <Card>
        {rows.map(([key, label, hint]) => (
          <View key={key} style={styles.row}>
            <View style={styles.rowText}>
              <Text style={typography.label}>{label}</Text>
              <Text style={typography.small}>{hint}</Text>
            </View>
            <Switch
              accessibilityLabel={label}
              value={consent[key]}
              disabled={saving || (key !== "ai_enabled" && !consent.ai_enabled)}
              onValueChange={(value) => toggle(key, value)}
            />
          </View>
        ))}
      </Card>
      {consent.ai_enabled ? (
        <>
          <SectionTitle>AI features</SectionTitle>
          <View style={styles.actions}>
            <Button title="AI Fitness Coach" onPress={() => router.push("/ai/chats?feature=fitness_coach")} />
            <Button title="AI Nutrition Assistant" variant="secondary" onPress={() => router.push("/ai/chats?feature=nutrition")} />
            {memberAccess ? (
              <>
                <Button title="Workout recommendation" variant="secondary" onPress={() => router.push("/ai/recommendations")} />
                <Button title="Progress predictions" variant="secondary" onPress={() => router.push("/ai/progress")} />
              </>
            ) : null}
          </View>
        </>
      ) : (
        <Text style={typography.small}>Turn on AI features to use the coach, nutrition assistant and predictions.</Text>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xxl },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.sm },
  rowText: { flex: 1, gap: 2 },
  actions: { gap: spacing.sm },
});
