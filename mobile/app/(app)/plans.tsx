import { describeError, formatDuration, formatMoney, type MembershipPlan } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../src/auth/session";
import { ErrorBanner } from "../../src/components/ErrorBanner";
import { Screen } from "../../src/components/Screen";
import { Badge, Card, EmptyState } from "../../src/components/ui";
import { useGym } from "../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../src/theme";

/** Active membership plans of the current gym (plans are created on the web dashboard). */
export default function PlansScreen() {
  const { gymId, can } = useGym();
  const [plans, setPlans] = useState<MembershipPlan[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const page = await api.plans.list(gymId, { is_active: true, limit: 100 });
      setPlans(page.items);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    }
  }, [gymId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!can("plans:read")) return <EmptyState title="No access" message="Your role cannot view plans." />;

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={async () => {
            setRefreshing(true);
            await load();
            setRefreshing(false);
          }}
        />
      }
    >
      <ErrorBanner message={error} />
      {plans === null && !error ? <ActivityIndicator color={colors.primary} /> : null}
      {plans?.length === 0 ? (
        <EmptyState title="No active plans" message="Owners and managers can create plans on the web dashboard." />
      ) : null}
      {plans?.map((plan) => (
        <Card key={plan.id}>
          <View style={styles.header}>
            <Text style={styles.name}>{plan.name}</Text>
            <Badge label={formatDuration(plan.duration_value, plan.duration_unit)} tone="info" />
          </View>
          <Text style={styles.price}>{formatMoney(plan.price, plan.currency)}</Text>
          {plan.description ? <Text style={typography.body}>{plan.description}</Text> : null}
          {plan.benefits.length > 0 ? (
            <View style={styles.benefits}>
              {plan.benefits.map((benefit) => (
                <Text key={benefit} style={typography.small}>
                  • {benefit}
                </Text>
              ))}
            </View>
          ) : null}
          <Text style={typography.small}>
            {[
              plan.grace_period_days > 0 ? `${plan.grace_period_days}-day grace period` : null,
              plan.max_visits ? `Up to ${plan.max_visits} visits` : null,
              plan.access_restrictions,
            ]
              .filter(Boolean)
              .join(" · ")}
          </Text>
        </Card>
      ))}
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  name: { fontSize: 17, fontWeight: "700", color: colors.text, flexShrink: 1 },
  price: { fontSize: 20, fontWeight: "700", color: colors.primary },
  benefits: { gap: 2 },
});
