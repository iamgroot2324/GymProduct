import { describeError, type AiConversationDetail } from "@gymnexus/api-client";
import { router, useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Alert, StyleSheet, Text, View } from "react-native";

import { MessageBubble } from "../../../../src/ai/AiParts";
import { api } from "../../../../src/auth/session";
import { Button } from "../../../../src/components/Button";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { TextField } from "../../../../src/components/TextField";
import { useGym } from "../../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../../src/theme";

/** One AI conversation. Replies are generated in the background, so the screen polls
 * (bounded) while a reply is pending. */
export default function AiChatScreen() {
  const { gymId } = useGym();
  const { conversationId } = useLocalSearchParams<{ conversationId: string }>();
  const [conv, setConv] = useState<AiConversationDetail | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!gymId || !conversationId) return;
    try {
      setConv(await api.ai.conversation(gymId, conversationId));
      setError(null);
    } catch (err) {
      setError(describeError(err));
    }
  }, [gymId, conversationId]);

  useFocusEffect(useCallback(() => { void load(); }, [load]));

  const pending = conv?.messages.some((m) => m.status === "reply_pending") ?? false;
  useEffect(() => {
    if (!pending) return;
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (tries > 40) clearInterval(timer);
      else void load();
    }, 2500);
    return () => clearInterval(timer);
  }, [pending, load]);

  if (!conv) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;

  async function send() {
    if (!gymId || !conversationId || !text.trim()) return;
    setSending(true);
    try {
      await api.ai.sendMessage(gymId, conversationId, text.trim());
      setText("");
      await load();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSending(false);
    }
  }

  function remove() {
    Alert.alert("Delete conversation?", "This cannot be undone.", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: () => {
          if (!gymId || !conversationId) return;
          api.ai.deleteConversation(gymId, conversationId).then(() => router.back(), (err: unknown) => setError(describeError(err)));
        },
      },
    ]);
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={error} />
      {!conv.history_enabled ? (
        <Text style={typography.small}>
          Temporary chat - deleted automatically{conv.expires_at ? ` on ${new Date(conv.expires_at).toLocaleString()}` : ""}.
        </Text>
      ) : null}
      {conv.messages.length === 0 ? <Text style={typography.small}>Ask your first question below.</Text> : null}
      {conv.messages.map((m) => (
        <MessageBubble key={m.id} message={m} />
      ))}
      {pending ? <Text style={typography.small}>The assistant is preparing a reply…</Text> : null}
      {conv.status === "active" ? (
        <View style={styles.composer}>
          <TextField label="Your message" value={text} onChangeText={setText} multiline maxLength={8000} />
          <Button title="Send" onPress={() => void send()} loading={sending} disabled={!text.trim() || pending} />
        </View>
      ) : (
        <Text style={typography.small}>This conversation is archived and read-only.</Text>
      )}
      <Button title="Delete conversation" variant="secondary" onPress={remove} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xxl },
  composer: { gap: spacing.sm, marginTop: spacing.md },
});
