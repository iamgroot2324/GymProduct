import { describeError, type Payment, type PaymentListParams } from "@gymnexus/api-client";
import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, FlatList, RefreshControl, StyleSheet, Text, TextInput, View } from "react-native";

import { api } from "../../../src/auth/session";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { ChipPicker, EmptyState } from "../../../src/components/ui";
import { PaymentRow } from "../../../src/finance/rows";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, radius, spacing, typography } from "../../../src/theme";

const PAGE_SIZE = 25;
type Filter = "all" | "pending_transfers" | "completed" | "failed" | "refunded";

const FILTERS: readonly { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "pending_transfers", label: "Pending transfers" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "refunded", label: "Refunded" },
];

function filterParams(filter: Filter): PaymentListParams {
  switch (filter) {
    case "pending_transfers":
      return { status: "pending", method: "bank_transfer" };
    case "all":
      return {};
    default:
      return { status: filter };
  }
}

/** Gym-wide payments; "Pending transfers" is the bank-transfer review queue. */
export default function PaymentsScreen() {
  const params = useLocalSearchParams<{ filter?: string }>();
  const { gymId, can } = useGym();
  const [filter, setFilter] = useState<Filter>(
    params.filter === "pending_transfers" ? "pending_transfers" : "all",
  );
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [payments, setPayments] = useState<Payment[]>([]);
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
      return api.payments.list(gymId, {
        ...filterParams(filter),
        q: query || undefined,
        limit: PAGE_SIZE,
        offset,
      });
    },
    [gymId, filter, query],
  );

  const reload = useCallback(async () => {
    const current = ++requestId.current;
    try {
      const page = await fetchPage(0);
      if (current !== requestId.current || !page) return;
      setPayments(page.items);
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
      void reload();
    }, [reload]),
  );

  async function loadMore() {
    if (loadingMore || loading || payments.length >= total) return;
    setLoadingMore(true);
    const current = requestId.current;
    try {
      const page = await fetchPage(payments.length);
      if (current === requestId.current && page) {
        setPayments((existing) => [...existing, ...page.items]);
        setTotal(page.total);
      }
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoadingMore(false);
    }
  }

  if (!can("payments:read")) {
    return <EmptyState title="No access" message="Your role cannot view payments in this gym." />;
  }

  return (
    <View style={styles.container}>
      <View style={styles.controls}>
        <TextInput
          value={search}
          onChangeText={setSearch}
          placeholder="Search member, reference, receipt or invoice"
          placeholderTextColor={colors.textMuted}
          accessibilityLabel="Search payments"
          autoCapitalize="none"
          autoCorrect={false}
          clearButtonMode="while-editing"
          style={styles.search}
        />
        <ChipPicker
          options={FILTERS}
          value={filter}
          onChange={(value) => {
            setLoading(true);
            setFilter(value);
          }}
        />
        {filter === "pending_transfers" ? (
          <Text style={typography.small}>
            Bank transfers stay pending until staff confirm the money arrived. Pending payments are
            never counted as revenue.
          </Text>
        ) : null}
        <ErrorBanner message={error} />
        <Text style={typography.small}>{loading ? "Loading…" : `${total} payment(s)`}</Text>
      </View>
      <FlatList
        data={payments}
        keyExtractor={(payment) => payment.id}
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
            <EmptyState
              title={filter === "pending_transfers" ? "No transfers awaiting review" : "No payments found"}
              message={filter === "pending_transfers" ? undefined : "Try a different search or filter."}
            />
          )
        }
        ListFooterComponent={loadingMore ? <ActivityIndicator color={colors.primary} /> : undefined}
        renderItem={({ item }) => <PaymentRow payment={item} showMember />}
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
});
