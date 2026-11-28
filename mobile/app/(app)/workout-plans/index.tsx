import {
  DIFFICULTY_LABELS,
  PLAN_STATUS_LABELS,
  WORKOUT_GOAL_LABELS,
  describeError,
  type PlanStatus,
  type WorkoutPlan,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Badge, ChipPicker, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

const PAGE_SIZE = 25;
type StatusFilter = PlanStatus | "all";
const STATUS_OPTIONS: readonly { value: StatusFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "published", label: "Published" },
  { value: "draft", label: "Drafts" },
];
const STATUS_TONE = { draft: "warning", published: "success", archived: "neutral" } as const;

/** Workout plan library (read-only on mobile; plans are built on the web dashboard). */
export default function WorkoutPlansScreen() {
  const router = useRouter();
  const { gymId, can } = useGym();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<StatusFilter>("published");
  const [items, setItems] = useState<WorkoutPlan[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 350);
    return () => clearTimeout(timer);
  }, [search]);

  const fetchPage = useCallback(
    async (offset: number) => {
      if (!gymId) return null;
      return api.workoutPlans.list(gymId, {
        q: query || undefined,
        status: status === "all" ? undefined : status,
        sort: "name",
        limit: PAGE_SIZE,
        offset,
      });
    },
    [gymId, query, status],
  );

  const reload = useCallback(async () => {
    const current = ++requestId.current;
    try {
      const page = await fetchPage(0);
      if (current !== requestId.current || !page) return;
      setItems(page.items);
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
  }, [fetchPage]);

  useFocusEffect(
    useCallback(() => {
      if (can("workouts:read")) void reload();
    }, [reload, can]),
  );

  async function loadMore() {
    if (loadingMore || loading || items.length >= total) return;
    setLoadingMore(true);
    const current = requestId.current;
    try {
      const page = await fetchPage(items.length);
      if (current === requestId.current && page) {
        setItems((existing) => [...existing, ...page.items]);
        setTotal(page.total);
      }
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoadingMore(false);
    }
  }

  if (!can("workouts:read")) {
    return <EmptyState title="No access" message="Your role cannot view workout plans." />;
  }

  return (
    <View style={styles.container}>
      <View style={styles.controls}>
        <TextInput
          value={search}
          onChangeText={setSearch}
          placeholder="Search plans"
          placeholderTextColor={colors.textMuted}
          accessibilityLabel="Search workout plans"
          autoCorrect={false}
          clearButtonMode="while-editing"
          style={styles.search}
        />
        <ChipPicker options={STATUS_OPTIONS} value={status} onChange={setStatus} />
        <ErrorBanner message={error} />
        <Text style={typography.small}>{loading ? "Loading…" : `${total} plan(s)`}</Text>
      </View>
      <FlatList
        data={items}
        keyExtractor={(item) => item.id}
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
        ListEmptyComponent={
          loading ? (
            <ActivityIndicator color={colors.primary} />
          ) : (
            <EmptyState title="No plans found" message="Plans are created in the web dashboard." />
          )
        }
        ListFooterComponent={loadingMore ? <ActivityIndicator color={colors.primary} /> : undefined}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${item.name}, ${PLAN_STATUS_LABELS[item.status]}`}
            onPress={() => router.push(`/workout-plans/${item.id}`)}
            style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
          >
            <Text style={styles.name}>{item.name}</Text>
            <Text style={typography.small}>
              {WORKOUT_GOAL_LABELS[item.goal]} · {DIFFICULTY_LABELS[item.difficulty]}
              {item.current_version ? ` · v${item.current_version}` : ""}
            </Text>
            <View style={styles.badges}>
              <Badge label={PLAN_STATUS_LABELS[item.status]} tone={STATUS_TONE[item.status]} />
              {item.owner_trainer ? <Badge label={item.owner_trainer.full_name} /> : null}
            </View>
          </Pressable>
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  controls: { padding: spacing.lg, gap: spacing.md },
  search: {
    minHeight: 48,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    paddingHorizontal: spacing.md,
    fontSize: 16,
    color: colors.text,
  },
  list: { paddingHorizontal: spacing.lg, paddingBottom: spacing.xxl, gap: spacing.sm },
  row: {
    gap: 2,
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
  },
  rowPressed: { backgroundColor: colors.background },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  badges: { flexDirection: "row", gap: spacing.xs, marginTop: spacing.xs, flexWrap: "wrap" },
});
