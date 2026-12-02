import { AI_CHAT_FEATURES, describeError, type AiChatFeature, type AiConversation } from "@gymnexus/api-client";
import { router, useFocusEffect, useLocalSearchParams, useNavigation } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Card, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../src/theme";

const MOBILE_FEATURES: AiChatFeature[] = ["fitness_coach", "nutrition"];

/** Conversation history for one assistant (coach or nutrition), including temporary chats. */
export default function AiChatsScreen() {
  const { gymId, can } = useGym();
  const params = useLocalSearchParams<{ feature?: string }>();
  const feature: AiChatFeature = MOBILE_FEATURES.includes(params.feature as AiChatFeature)
    ? (params.feature as AiChatFeature)
    : "fitness_coach";
  const navigation = useNavigation();
  const [items, setItems] = useState<AiConversation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => navigation.setOptions({ title: AI_CHAT_FEATURES[feature].label }), [navigation, feature]);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const page = await api.ai.conversations(gymId, { limit: 100, status: "active" });
      setItems(page.items.filter((c) => c.feature === feature));
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, feature]);

  useFocusEffect(useCallback(() => { void load(); }, [load]));

  if (!can("ai:use")) return <EmptyState title="No access" message="AI features are not available for your role." />;

  async function startNew() {
    if (!gymId) return;
    setBusy(true);
    try {
      const created = await api.ai.createConversation(gymId, feature);
      router.push(`/ai/chat/${created.id}`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen edges={["bottom"]} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}>
      <ErrorBanner message={error} />
      <Button title="New chat" onPress={() => void startNew()} loading={busy} />
      {items === null ? (
        <ActivityIndicator style={styles.spinner} color={colors.primary} />
      ) : items.length === 0 ? (
        <EmptyState title="No conversations yet" message="Start a new chat to ask a question." />
      ) : (
        items.map((c) => (
          <Pressable key={c.id} accessibilityRole="button" onPress={() => router.push(`/ai/chat/${c.id}`)}>
            <Card>
              <View style={styles.item}>
                <Text style={typography.label} numberOfLines={1}>{c.title ?? "New conversation"}</Text>
                <Text style={typography.small}>
                  {c.history_enabled
                    ? new Date(c.last_message_at ?? c.created_at).toLocaleString()
                    : `Temporary · deleted ${c.expires_at ? new Date(c.expires_at).toLocaleString() : "soon"}`}
                </Text>
              </View>
            </Card>
          </Pressable>
        ))
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xxl },
  item: { gap: 2 },
});
