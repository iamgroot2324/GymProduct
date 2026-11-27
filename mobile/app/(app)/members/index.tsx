import {
  describeError,
  type GymMember,
  MEMBER_STATUS_LABELS,
  MEMBERSHIP_STATE_LABELS,
  type MemberStatus,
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
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Avatar, Badge, ChipPicker, EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { MEMBER_STATUS_TONE, MEMBERSHIP_TONE } from "../../../src/members/status";
import { colors, radius, spacing, typography } from "../../../src/theme";

const PAGE_SIZE = 25;
type StatusFilter = MemberStatus | "all";
const STATUS_OPTIONS: readonly { value: StatusFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive" },
  { value: "suspended", label: "Suspended" },
];

export default function MembersScreen() {
  const router = useRouter();
  const { gymId, can } = useGym();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [members, setMembers] = useState<GymMember[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  // Debounce typing so every keystroke does not hit the API.
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 350);
    return () => clearTimeout(timer);
  }, [search]);

  const fetchPage = useCallback(
    async (offset: number) => {
      if (!gymId) return null;
      return api.members.list(gymId, {
        q: query || undefined,
        status: status === "all" ? undefined : status,
        sort: "full_name",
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
      setMembers(page.items);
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

  // Reload when filters change and whenever the screen regains focus (e.g. after
  // registering or editing a member).
  useFocusEffect(
    useCallback(() => {
      void reload();
    }, [reload]),
  );

  async function loadMore() {
    if (loadingMore || loading || members.length >= total) return;
    setLoadingMore(true);
    const current = requestId.current;
    try {
      const page = await fetchPage(members.length);
      if (current === requestId.current && page) {
        setMembers((existing) => [...existing, ...page.items]);
        setTotal(page.total);
      }
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoadingMore(false);
    }
  }

  if (!can("members:read")) {
    return <EmptyState title="No access" message="Your role cannot view members in this gym." />;
  }

  return (
    <View style={styles.container}>
      <View style={styles.controls}>
        <TextInput
          value={search}
          onChangeText={setSearch}
          placeholder={can("members:read_contact") ? "Search name, code, email or phone" : "Search name or code"}
          placeholderTextColor={colors.textMuted}
          accessibilityLabel="Search members"
          autoCapitalize="none"
          autoCorrect={false}
          clearButtonMode="while-editing"
          style={styles.search}
        />
        <ChipPicker options={STATUS_OPTIONS} value={status} onChange={setStatus} />
        {can("members:create") ? (
          <Button title="Register member" onPress={() => router.push("/members/new")} />
        ) : null}
        <ErrorBanner message={error} />
        <Text style={typography.small}>{loading ? "Loading…" : `${total} member(s)`}</Text>
      </View>
      <FlatList
        data={members}
        keyExtractor={(member) => member.id}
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
            <EmptyState title="No members found" message="Try a different search or filter." />
          )
        }
        ListFooterComponent={loadingMore ? <ActivityIndicator color={colors.primary} /> : undefined}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${item.full_name}, ${item.member_code}, ${MEMBER_STATUS_LABELS[item.status]}`}
            onPress={() => router.push(`/members/${item.id}`)}
            style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
          >
            <Avatar name={item.full_name} />
            <View style={styles.rowBody}>
              <Text style={styles.name}>{item.full_name}</Text>
              <Text style={typography.small}>{item.member_code}</Text>
              <View style={styles.badges}>
                <Badge label={MEMBER_STATUS_LABELS[item.status]} tone={MEMBER_STATUS_TONE[item.status]} />
                <Badge
                  label={MEMBERSHIP_STATE_LABELS[item.membership.status]}
                  tone={MEMBERSHIP_TONE[item.membership.status]}
                />
              </View>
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
    flexDirection: "row",
    gap: spacing.md,
    alignItems: "center",
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
  },
  rowPressed: { backgroundColor: colors.background },
  rowBody: { flex: 1, gap: 2 },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  badges: { flexDirection: "row", gap: spacing.xs, marginTop: spacing.xs, flexWrap: "wrap" },
});
