import { describeError, formatInGymTime, type InboxNotification } from "@gymnexus/api-client";
import { type Href, useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../src/auth/session";
import { Button } from "../../src/components/Button";
import { ErrorBanner } from "../../src/components/ErrorBanner";
import { Screen } from "../../src/components/Screen";
import { EmptyState } from "../../src/components/ui";
import { useGym } from "../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../src/theme";

/** App screen for a notification, if there is one for this kind of account. */
function screenFor(n: InboxNotification, isMember: boolean): Href | null {
  switch (n.related_type) {
    case "training_session":
      return isMember ? "/sessions" : n.related_id ? `/session/${n.related_id}` : "/schedule";
    case "workout_assignment":
      return isMember && n.related_id ? `/my-workouts/${n.related_id}` : null;
    case "workout_plan":
      return !isMember && n.related_id ? `/workout-plans/${n.related_id}` : null;
    default:
      return null;
  }
}

export default function NotificationsScreen() {
  const router = useRouter();
  const { gymId, activeMembership } = useGym();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const isMember = activeMembership?.role === "member";
  const [items, setItems] = useState<InboxNotification[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setItems((await api.inbox.list(gymId, { limit: 50 })).items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  async function open(n: InboxNotification) {
    if (!gymId) return;
    if (!n.read_at) {
      try {
        await api.inbox.markRead(gymId, n.id);
        setItems((list) => list?.map((x) => (x.id === n.id ? { ...x, read_at: new Date().toISOString() } : x)) ?? null);
      } catch (markError) {
        setError(describeError(markError));
      }
    }
    const target = screenFor(n, isMember);
    if (target) router.push(target);
  }

  if (!items) return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  const unread = items.filter((n) => !n.read_at).length;

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <ErrorBanner message={error} />
      <Text style={typography.small}>{unread} unread</Text>
      {unread > 0 && gymId ? (
        <Button
          title="Mark all as read"
          variant="secondary"
          onPress={() => void api.inbox.markAllRead(gymId).then(load, (markError: unknown) => setError(describeError(markError)))}
        />
      ) : null}
      {items.length === 0 ? <EmptyState title="No notifications" message="Updates about your training appear here." /> : null}
      {items.map((n) => (
        <Pressable
          key={n.id}
          accessibilityRole="button"
          accessibilityLabel={`${n.read_at ? "" : "Unread. "}${n.subject}`}
          onPress={() => void open(n)}
          style={({ pressed }) => [styles.row, !n.read_at && styles.unread, pressed && styles.pressed]}
        >
          <View style={styles.header}>
            {!n.read_at ? <View style={styles.dot} /> : null}
            <Text style={[styles.subject, !n.read_at && styles.bold]}>{n.subject}</Text>
          </View>
          <Text style={styles.body}>{n.body}</Text>
          <Text style={typography.small}>{formatInGymTime(n.created_at, tz)}</Text>
        </Pressable>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  row: { backgroundColor: colors.surface, borderColor: colors.border, borderWidth: 1, borderRadius: radius.lg, padding: spacing.md, gap: 4 },
  unread: { borderColor: colors.primary },
  pressed: { backgroundColor: colors.background },
  header: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  dot: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.primary },
  subject: { fontSize: 15, color: colors.text, flexShrink: 1 },
  bold: { fontWeight: "700" },
  body: { fontSize: 14, color: colors.textMuted },
});
