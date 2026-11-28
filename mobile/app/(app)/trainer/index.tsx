import {
  describeError,
  formatInGymTime,
  type TrainerDashboard,
  type TrainerMemberLink,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

/** The signed-in trainer's dashboard: workload, next sessions and assigned members. */
export default function TrainerHomeScreen() {
  const router = useRouter();
  const { gymId, activeMembership } = useGym();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const isTrainer = activeMembership?.role === "trainer";
  const [dashboard, setDashboard] = useState<TrainerDashboard | null>(null);
  const [members, setMembers] = useState<TrainerMemberLink[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const mine = await api.trainers.mine(gymId);
      setDashboard(mine);
      setMembers((await api.trainers.members(gymId, mine.trainer.id, { limit: 100 })).items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      if (isTrainer) void load();
    }, [load, isTrainer]),
  );

  if (!isTrainer) return <EmptyState title="No access" message="This screen is for trainer accounts." />;
  if (!dashboard) {
    return error ? <ErrorBanner message={error} /> : <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  }
  const { trainer, stats, next_sessions: next } = dashboard;

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void load(); }} />}
    >
      <ErrorBanner message={error} />
      <Text style={typography.title}>{trainer.full_name}</Text>
      <Card>
        <Field label="Assigned members" value={String(stats.active_members)} />
        <Field label="Upcoming sessions" value={`${stats.upcoming_sessions} (${stats.sessions_next_7_days} in the next 7 days)`} />
        <Field label="Completed (30 days)" value={String(stats.completed_sessions_30_days)} />
        <Field label="No-shows (30 days)" value={String(stats.no_show_sessions_30_days)} />
        <Field label="Weekly available hours" value={String(stats.weekly_available_hours)} />
      </Card>
      <SectionTitle>Next sessions</SectionTitle>
      {next.length === 0 ? <Text style={typography.small}>No upcoming sessions.</Text> : null}
      {next.map((s) => (
        <Pressable
          key={s.id}
          accessibilityRole="button"
          accessibilityLabel={`Session with ${s.member_name}, ${formatInGymTime(s.starts_at, tz)}`}
          onPress={() => router.push(`/session/${s.id}`)}
          style={({ pressed }) => [styles.row, pressed && styles.pressed]}
        >
          <Text style={styles.name}>{s.member_name}</Text>
          <Text style={typography.small}>{formatInGymTime(s.starts_at, tz)}</Text>
        </Pressable>
      ))}
      <SectionTitle>My members</SectionTitle>
      {members.length === 0 ? <Text style={typography.small}>No members are assigned to you yet.</Text> : null}
      {members.map((link) => (
        <Pressable
          key={link.id}
          accessibilityRole="button"
          accessibilityLabel={`${link.member.full_name}, view workout progress`}
          onPress={() => router.push(`/trainer/member/${link.member.id}`)}
          style={({ pressed }) => [styles.row, pressed && styles.pressed]}
        >
          <View>
            <Text style={styles.name}>{link.member.full_name}</Text>
            <Text style={typography.small}>{link.member.member_code}</Text>
          </View>
        </Pressable>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  spinner: { marginTop: spacing.xl },
  row: { backgroundColor: colors.surface, borderColor: colors.border, borderWidth: 1, borderRadius: radius.lg, padding: spacing.md, gap: 2, minHeight: 48 },
  pressed: { backgroundColor: colors.background },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
});
