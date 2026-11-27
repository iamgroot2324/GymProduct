import {
  describeError,
  formatDuration,
  formatMoney,
  GENDER_LABELS,
  MEMBER_STATUS_LABELS,
  MEMBERSHIP_STATE_LABELS,
  type MemberStatus,
  SUBSCRIPTION_STATUS_LABELS,
  type Subscription,
} from "@gymnexus/api-client";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Alert, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../../src/auth/session";
import { Button } from "../../../../src/components/Button";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { Avatar, Badge, Card, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { MemberBilling } from "../../../../src/finance/MemberBilling";
import { useGym } from "../../../../src/gym/GymProvider";
import {
  formatDate,
  MEMBER_STATUS_TONE,
  MEMBERSHIP_TONE,
  SUBSCRIPTION_TONE,
} from "../../../../src/members/status";
import { useMember } from "../../../../src/members/useMember";
import { colors, spacing, typography } from "../../../../src/theme";

const STATUS_ACTIONS: Record<MemberStatus, readonly { to: MemberStatus; label: string }[]> = {
  active: [
    { to: "suspended", label: "Suspend" },
    { to: "inactive", label: "Deactivate" },
  ],
  inactive: [{ to: "active", label: "Reactivate" }],
  suspended: [{ to: "active", label: "Reactivate" }],
};

export default function MemberDetailScreen() {
  const { memberId } = useLocalSearchParams<{ memberId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const canSeeSubscriptions = can("subscriptions:read");
  const { member, history, error, loading, reload, setMember } = useMember(
    gymId,
    memberId,
    canSeeSubscriptions,
  );
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  if (loading && !member) return <ActivityIndicator style={styles.loading} color={colors.primary} />;
  if (!member || !gymId) return <EmptyState title="Member unavailable" message={error ?? undefined} />;
  const activeGymId = gymId;
  const current = member;

  function changeStatus(to: MemberStatus, label: string) {
    Alert.alert(`${label} ${current.full_name}?`, undefined, [
      { text: "Cancel", style: "cancel" },
      {
        text: label,
        style: to === "active" ? "default" : "destructive",
        onPress: async () => {
          setBusy(true);
          setActionError(null);
          try {
            setMember(await api.members.setStatus(activeGymId, current.id, to));
          } catch (statusError) {
            setActionError(describeError(statusError));
          } finally {
            setBusy(false);
          }
        },
      },
    ]);
  }

  function renew(subscription: Subscription) {
    Alert.alert(
      `Renew ${subscription.plan_name}?`,
      "A new period starts the day after the current one ends (or today if it has expired). It is created unpaid.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Renew",
          onPress: async () => {
            setBusy(true);
            setActionError(null);
            try {
              await api.subscriptions.renew(activeGymId, subscription.id);
              await reload();
            } catch (renewError) {
              setActionError(describeError(renewError));
            } finally {
              setBusy(false);
            }
          },
        },
      ],
    );
  }

  const membership = current.membership;
  const renewable = history.find((s) => s.id === membership.subscription_id && s.status !== "cancelled");

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={async () => {
            setRefreshing(true);
            await reload();
            setRefreshing(false);
          }}
        />
      }
    >
      <Stack.Screen options={{ title: current.full_name }} />
      <View style={styles.header}>
        <Avatar name={current.full_name} size={64} />
        <View style={styles.headerText}>
          <Text style={styles.name} accessibilityRole="header">
            {current.full_name}
          </Text>
          <Text style={typography.small}>{current.member_code}</Text>
          <Badge label={MEMBER_STATUS_LABELS[current.status]} tone={MEMBER_STATUS_TONE[current.status]} />
        </View>
      </View>
      <ErrorBanner message={actionError ?? error} />

      <Card>
        <SectionTitle>Membership</SectionTitle>
        <Badge label={MEMBERSHIP_STATE_LABELS[membership.status]} tone={MEMBERSHIP_TONE[membership.status]} />
        {membership.status !== "none" ? (
          <>
            <Field label="Plan" value={membership.plan_name} />
            <Field
              label="Period"
              value={`${formatDate(membership.start_date)} – ${formatDate(membership.end_date)}`}
            />
          </>
        ) : (
          <Text style={typography.small}>No membership plan yet.</Text>
        )}
        {can("subscriptions:create") && current.status === "active" ? (
          <Button
            title="Assign plan"
            onPress={() => router.push(`/members/${current.id}/assign`)}
            disabled={busy}
          />
        ) : null}
        {can("subscriptions:create") && current.status === "active" && renewable ? (
          <Button title="Renew current plan" variant="secondary" onPress={() => renew(renewable)} disabled={busy} />
        ) : null}
      </Card>

      <Card>
        <SectionTitle>Profile</SectionTitle>
        {current.contact_visible ? (
          <>
            <Field label="Email" value={current.email} />
            <Field label="Phone" value={current.phone} />
            <Field label="Address" value={current.address} />
          </>
        ) : (
          <Text style={typography.small}>Contact details are hidden for your role.</Text>
        )}
        <Field label="Date of birth" value={formatDate(current.date_of_birth)} />
        <Field label="Gender" value={current.gender ? GENDER_LABELS[current.gender] : null} />
        <Field
          label="Emergency contact"
          value={
            [current.emergency_contact_name, current.emergency_contact_phone].filter(Boolean).join(" · ") ||
            null
          }
        />
        <Field label="Joined" value={formatDate(current.joined_on)} />
        {current.status_reason ? <Field label="Status reason" value={current.status_reason} /> : null}
        {can("members:notes") ? <Field label="Private notes" value={current.notes} /> : null}
        {can("members:update") ? (
          <Button title="Edit details" variant="secondary" onPress={() => router.push(`/members/${current.id}/edit`)} />
        ) : null}
        {can("members:manage_status")
          ? STATUS_ACTIONS[current.status].map((action) => (
              <Button
                key={action.to}
                title={action.label}
                variant="secondary"
                disabled={busy}
                onPress={() => changeStatus(action.to, action.label)}
              />
            ))
          : null}
      </Card>

      {canSeeSubscriptions ? (
        <Card>
          <SectionTitle>Subscription history</SectionTitle>
          {history.length === 0 ? <Text style={typography.small}>No subscriptions yet.</Text> : null}
          {history.map((subscription) => (
            <View key={subscription.id} style={styles.subscription}>
              <View style={styles.subscriptionHeader}>
                <Text style={typography.label}>{subscription.plan_name}</Text>
                <Badge
                  label={SUBSCRIPTION_STATUS_LABELS[subscription.status]}
                  tone={SUBSCRIPTION_TONE[subscription.status]}
                />
              </View>
              <Text style={typography.small}>
                {formatDate(subscription.start_date)} – {formatDate(subscription.end_date)} ·{" "}
                {formatDuration(subscription.duration_value, subscription.duration_unit)}
              </Text>
              <Text style={typography.small}>
                {formatMoney(subscription.final_amount, subscription.currency)}
                {subscription.discount_amount !== "0.00"
                  ? ` (discount ${formatMoney(subscription.discount_amount)})`
                  : ""}{" "}
                · {subscription.payment_status === "unpaid" ? "Unpaid" : subscription.payment_status}
              </Text>
              {subscription.cancellation_reason ? (
                <Text style={typography.small}>Cancelled: {subscription.cancellation_reason}</Text>
              ) : null}
            </View>
          ))}
        </Card>
      ) : null}

      <MemberBilling memberId={current.id} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  loading: { marginTop: spacing.xxl },
  header: { flexDirection: "row", gap: spacing.lg, alignItems: "center" },
  headerText: { flex: 1, gap: spacing.xs },
  name: { fontSize: 22, fontWeight: "700", color: colors.text },
  subscription: {
    gap: 2,
    paddingTop: spacing.sm,
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  subscriptionHeader: { flexDirection: "row", justifyContent: "space-between", gap: spacing.sm },
});
