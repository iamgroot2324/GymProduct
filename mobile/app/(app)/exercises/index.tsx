import {
  DIFFICULTY_LABELS,
  EXERCISE_CATEGORY_LABELS,
  describeError,
  exerciseRecommendation,
  type Difficulty,
  type Exercise,
  type ExerciseCategory,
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
import { DIFFICULTY_TONE } from "../../../src/exercises/tones";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

const PAGE_SIZE = 25;
type CategoryFilter = ExerciseCategory | "all";
type DifficultyFilter = Difficulty | "all";
const CATEGORY_OPTIONS: readonly { value: CategoryFilter; label: string }[] = [
  { value: "all", label: "All" },
  ...(Object.entries(EXERCISE_CATEGORY_LABELS) as [ExerciseCategory, string][]).map(([value, label]) => ({ value, label })),
];
const DIFFICULTY_OPTIONS: readonly { value: DifficultyFilter; label: string }[] = [
  { value: "all", label: "Any level" },
  ...(Object.entries(DIFFICULTY_LABELS) as [Difficulty, string][]).map(([value, label]) => ({ value, label })),
];

/** Browse the exercise library (shared system exercises + the gym's own). */
export default function ExercisesScreen() {
  const router = useRouter();
  const { gymId, can } = useGym();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<CategoryFilter>("all");
  const [difficulty, setDifficulty] = useState<DifficultyFilter>("all");
  const [equipment, setEquipment] = useState<string>("all");
  const [equipmentOptions, setEquipmentOptions] = useState<string[]>([]);
  const [items, setItems] = useState<Exercise[]>([]);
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

  useEffect(() => {
    if (!gymId || !can("exercises:read")) return;
    api.exercises.facets(gymId).then(
      (facets) => setEquipmentOptions(facets.equipment),
      () => undefined, // the equipment filter is optional
    );
  }, [gymId, can]);

  const fetchPage = useCallback(
    async (offset: number) => {
      if (!gymId) return null;
      return api.exercises.list(gymId, {
        q: query || undefined,
        category: category === "all" ? undefined : category,
        difficulty: difficulty === "all" ? undefined : difficulty,
        equipment: equipment === "all" ? undefined : equipment,
        sort: "name",
        limit: PAGE_SIZE,
        offset,
      });
    },
    [gymId, query, category, difficulty, equipment],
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
      if (can("exercises:read")) void reload();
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

  if (!can("exercises:read")) {
    return <EmptyState title="No access" message="Your role cannot view the exercise library." />;
  }

  return (
    <View style={styles.container}>
      <View style={styles.controls}>
        <TextInput
          value={search}
          onChangeText={setSearch}
          placeholder="Search name or target muscle"
          placeholderTextColor={colors.textMuted}
          accessibilityLabel="Search exercises"
          autoCapitalize="none"
          autoCorrect={false}
          clearButtonMode="while-editing"
          style={styles.search}
        />
        <ChipPicker options={CATEGORY_OPTIONS} value={category} onChange={setCategory} />
        <ChipPicker options={DIFFICULTY_OPTIONS} value={difficulty} onChange={setDifficulty} />
        {equipmentOptions.length > 0 ? (
          <ChipPicker
            options={[{ value: "all", label: "Any equipment" }, ...equipmentOptions.map((e) => ({ value: e, label: e }))]}
            value={equipment}
            onChange={setEquipment}
          />
        ) : null}
        <ErrorBanner message={error} />
        <Text style={typography.small}>{loading ? "Loading…" : `${total} exercise(s)`}</Text>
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
            <EmptyState title="No exercises found" message="Try a different search or filter." />
          )
        }
        ListFooterComponent={loadingMore ? <ActivityIndicator color={colors.primary} /> : undefined}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${item.name}, ${EXERCISE_CATEGORY_LABELS[item.category]}, ${DIFFICULTY_LABELS[item.difficulty]}`}
            onPress={() => router.push(`/exercises/${item.id}`)}
            style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
          >
            <Text style={styles.name}>{item.name}</Text>
            <Text style={typography.small}>
              {EXERCISE_CATEGORY_LABELS[item.category]} · {exerciseRecommendation(item)}
            </Text>
            <View style={styles.badges}>
              <Badge label={DIFFICULTY_LABELS[item.difficulty]} tone={DIFFICULTY_TONE[item.difficulty]} />
              <Badge label={item.source === "system" ? "Shared" : "Gym"} tone="neutral" />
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
