import {
  ATTENDANCE_METHOD_LABELS,
  type AttendanceRecord,
  describeError,
  formatInGymTime,
  formatVisitDuration,
} from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { ActivityIndicator, Alert, FlatList, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Avatar, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

/** Members currently checked in, with check-out for front-desk staff. */
export default function CurrentVisitorsScreen() {
  const { gymId, activeMembership, can } = useGym();
  const timeZone = activeMembership?.gym.timezone ?? "UTC";
  const canCheckOut = can("attendance:check_in");
  const [visitors, setVisitors] = useState<AttendanceRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const requestId = useRef(0);

  const reload = useCallback(async () => {
    if (!gymId) return;
    const current = ++requestId.current;
    try {
      const rows = await api.attendance.current(gymId);
      if (current !== requestId.current) return;
      setVisitors(rows);
      setNow(Date.now());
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
      const timer = setInterval(() => void reload(), 60_000);
      return () => clearInterval(timer);
    }, [reload]),
  );

  function confirmCheckOut(visit: AttendanceRecord) {
    Alert.alert("Check out", `Check out ${visit.member.full_name} now?`, [
      { text: "Cancel", style: "cancel" },
      { text: "Check out", onPress: () => void checkOut(visit) },
    ]);
  }

  async function checkOut(visit: AttendanceRecord) {
    if (!gymId) return;
    setBusyId(visit.id);
    try {
      await api.attendance.checkOut(gymId, visit.id);
      setVisitors((rows) => rows.filter((row) => row.id !== visit.id));
    } catch (checkOutError) {
      setError(describeError(checkOutError));
      void reload();
    } finally {
      setBusyId(null);
    }
  }

  if (!can("attendance:read")) {
    return <EmptyState title="No access" message="Your role cannot view attendance." />;
  }

  return (
    <FlatList
      data={visitors}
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
      ListHeaderComponent={
        <View style={styles.header}>
          <ErrorBanner message={error} />
          <Text style={typography.small}>
            {loading ? "Loading…" : `${visitors.length} member(s) in the gym`}
          </Text>
        </View>
      }
      ListEmptyComponent={
        loading ? (
          <ActivityIndicator color={colors.primary} />
        ) : (
          <EmptyState title="Nobody is checked in" message="Scanned members appear here." />
        )
      }
      renderItem={({ item }) => {
        const elapsed = Math.max(0, Math.floor((now - Date.parse(item.check_in_at)) / 1000));
        return (
          <View style={styles.row}>
            <Avatar name={item.member.full_name} />
            <View style={styles.info}>
              <Text style={styles.name}>{item.member.full_name}</Text>
              <Text style={typography.small}>
                {item.member.member_code} · in since{" "}
                {formatInGymTime(item.check_in_at, timeZone, { timeOnly: true })} (
                {formatVisitDuration(elapsed)}) · {ATTENDANCE_METHOD_LABELS[item.method]}
              </Text>
            </View>
            {canCheckOut ? (
              <View style={styles.action}>
                <Button
                  title="Check out"
                  variant="secondary"
                  loading={busyId === item.id}
                  onPress={() => confirmCheckOut(item)}
                />
              </View>
            ) : null}
          </View>
        );
      }}
    />
  );
}

const styles = StyleSheet.create({
  list: { padding: spacing.lg, gap: spacing.sm, paddingBottom: spacing.xxl },
  header: { gap: spacing.sm, marginBottom: spacing.sm },
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
  },
  info: { flex: 1, gap: 2 },
  name: { fontSize: 16, fontWeight: "700", color: colors.text },
  action: { minWidth: 110 },
});
