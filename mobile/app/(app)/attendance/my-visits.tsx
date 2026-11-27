import {
  ATTENDANCE_METHOD_LABELS,
  ATTENDANCE_STATUS_LABELS,
  type AttendanceRecord,
  describeError,
  formatInGymTime,
  formatVisitDuration,
  type MemberAttendanceSummary,
} from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { ActivityIndicator, FlatList, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Card, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

const PAGE_SIZE = 25;

/** The signed-in member's visit statistics and history. */
export default function MyVisitsScreen() {
  const { gymId, activeMembership, can } = useGym();
  const timeZone = activeMembership?.gym.timezone ?? "UTC";
  const [summary, setSummary] = useState<MemberAttendanceSummary | null>(null);
  const [visits, setVisits] = useState<AttendanceRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  const reload = useCallback(async () => {
    if (!gymId) return;
    const current = ++requestId.current;
    try {
      const [stats, page] = await Promise.all([
        api.me.attendanceSummary(gymId),
        api.me.attendance(gymId, { limit: PAGE_SIZE, offset: 0 }),
      ]);
      if (current !== requestId.current) return;
      setSummary(stats);
      setVisits(page.items);
      setTotal(page.total);
      setError(null);
    } catch (loadError) {
      if (current === requestId.current) setError(describeError(loadError));
    } finally {
      if (current === requestId.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      void reload();
    }, [reload]),
  );

  async function loadMore() {
    if (!gymId || loadingMore || loading || visits.length >= total) return;
    setLoadingMore(true);
    const current = requestId.current;
    try {
      const page = await api.me.attendance(gymId, { limit: PAGE_SIZE, offset: visits.length });
      if (current === requestId.current) {
        setVisits((existing) => [...existing, ...page.items]);
        setTotal(page.total);
      }
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoadingMore(false);
    }
  }

  if (!can("self:attendance") || !activeMembership?.member_id) {
    return <EmptyState title="Not available" message="Visit history is for member accounts." />;
  }

  return (
    <FlatList
      data={visits}
      keyExtractor={(visit) => visit.id}
      contentContainerStyle={styles.list}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={() => {
            setRefreshing(true);
            void reload();
          }}
        />
      }
      onEndReachedThreshold={0.4}
      onEndReached={() => void loadMore()}
      ListHeaderComponent={
        <View style={styles.header}>
          <ErrorBanner message={error} />
          {summary ? (
            <View style={styles.stats}>
              <Stat label="Total visits" value={String(summary.total_visits)} />
              <Stat label="Last 30 days" value={String(summary.visits_last_30_days)} />
              <Stat
                label="Last visit"
                value={formatInGymTime(summary.last_visit_at, timeZone, { dateOnly: true })}
              />
              <Stat
                label="Average stay"
                value={summary.average_duration_minutes !== null ? `${Math.round(summary.average_duration_minutes)} min` : "-"}
              />
            </View>
          ) : null}
          {summary && summary.weekly.some((w) => w.visits > 0) ? <WeeklyBars weekly={summary.weekly} /> : null}
          <Text style={typography.small}>{loading ? "Loading…" : `${total} visit(s)`}</Text>
        </View>
      }
      ListEmptyComponent={
        loading ? (
          <ActivityIndicator color={colors.primary} />
        ) : (
          <EmptyState title="No visits yet" message="Your check-ins will appear here." />
        )
      }
      ListFooterComponent={loadingMore ? <ActivityIndicator color={colors.primary} /> : undefined}
      renderItem={({ item }) => (
        <Card>
          <Text style={typography.label}>
            {formatInGymTime(item.check_in_at, timeZone)}
          </Text>
          <Text style={typography.small}>
            {ATTENDANCE_STATUS_LABELS[item.status]} · {ATTENDANCE_METHOD_LABELS[item.method]}
            {item.check_out_at
              ? ` · out ${formatInGymTime(item.check_out_at, timeZone, { timeOnly: true })} · ${formatVisitDuration(item.duration_seconds)}`
              : ""}
          </Text>
        </Card>
      )}
    />
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.stat} accessible accessibilityLabel={`${label}: ${value}`}>
      <Text style={typography.small}>{label}</Text>
      <Text style={styles.statValue}>{value}</Text>
    </View>
  );
}

function WeeklyBars({ weekly }: { weekly: MemberAttendanceSummary["weekly"] }) {
  const max = Math.max(1, ...weekly.map((w) => w.visits));
  return (
    <View
      style={styles.bars}
      accessible
      accessibilityLabel={`Visits per week for the last ${weekly.length} weeks: ${weekly.map((w) => w.visits).join(", ")}`}
    >
      {weekly.map((w) => (
        <View key={w.week_start} style={styles.barSlot}>
          <View style={[styles.bar, { height: 4 + (56 * w.visits) / max }]} />
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  list: { padding: spacing.lg, gap: spacing.sm, paddingBottom: spacing.xxl },
  header: { gap: spacing.md, marginBottom: spacing.sm },
  stats: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  stat: {
    flexBasis: "47%",
    flexGrow: 1,
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: spacing.xs,
  },
  statValue: { fontSize: 20, fontWeight: "700", color: colors.text },
  bars: { flexDirection: "row", alignItems: "flex-end", height: 64, gap: 4 },
  barSlot: { flex: 1, justifyContent: "flex-end" },
  bar: { backgroundColor: colors.primary, borderRadius: 3 },
});
