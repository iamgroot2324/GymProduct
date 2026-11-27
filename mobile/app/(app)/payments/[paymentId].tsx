import {
  describeError,
  formatMoney,
  isApiError,
  PAYMENT_STATUS_LABELS,
  type PaymentDetail,
  validateReason,
} from "@gymnexus/api-client";
import { Stack, useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, Alert, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { TextField } from "../../../src/components/TextField";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../src/components/ui";
import { methodText } from "../../../src/finance/rows";
import { formatDateTime, isPositive, PAYMENT_TONE } from "../../../src/finance/status";
import { useGym } from "../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../src/theme";

function actionError(error: unknown): string {
  if (isApiError(error) && error.code === "payment_not_pending") {
    return "This payment is no longer pending (someone else may have reviewed it). Pull to refresh.";
  }
  return describeError(error);
}

/** Payment status, receipt details, refunds and (for staff) bank-transfer review. */
export default function PaymentDetailScreen() {
  const { paymentId } = useLocalSearchParams<{ paymentId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const [payment, setPayment] = useState<PaymentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      setPayment(await api.payments.get(gymId, paymentId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [gymId, paymentId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!can("payments:read")) {
    return <EmptyState title="No access" message="Your role cannot view payments." />;
  }
  if (loading && !payment) return <ActivityIndicator style={styles.loading} color={colors.primary} />;
  if (!payment || !gymId) return <EmptyState title="Payment unavailable" message={error ?? undefined} />;
  const activeGymId = gymId;
  const current = payment;
  const money = (value: string) => formatMoney(value, current.currency);
  const reviewable =
    current.method === "bank_transfer" && current.status === "pending" && can("payments:verify");

  function approve() {
    Alert.alert(
      `Approve ${money(current.amount)}?`,
      "Only approve once the money is visible in the gym's bank account. A receipt is issued and the invoice balance is reduced.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Approve",
          onPress: async () => {
            setBusy(true);
            setError(null);
            try {
              setPayment(await api.payments.approve(activeGymId, current.id));
            } catch (approveError) {
              setError(actionError(approveError));
            } finally {
              setBusy(false);
            }
          },
        },
      ],
    );
  }

  async function reject() {
    const problem = validateReason(reason);
    setReasonError(problem);
    if (problem) return;
    setBusy(true);
    setError(null);
    try {
      setPayment(await api.payments.reject(activeGymId, current.id, reason.trim()));
      setRejecting(false);
      setReason("");
    } catch (rejectError) {
      setError(actionError(rejectError));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen
      edges={["bottom"]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={() => {
            setRefreshing(true);
            void load();
          }}
        />
      }
    >
      <Stack.Screen options={{ title: current.receipt_number ?? "Payment" }} />
      <ErrorBanner message={error} />
      <Card>
        <View style={styles.header}>
          <Text style={styles.amount} accessibilityRole="header">
            {money(current.amount)}
          </Text>
          <Badge label={PAYMENT_STATUS_LABELS[current.status]} tone={PAYMENT_TONE[current.status]} />
        </View>
        {current.status === "pending" ? (
          <Text style={styles.pending}>
            {current.method === "bank_transfer"
              ? "Awaiting verification by staff. Not counted as paid yet."
              : "Awaiting confirmation from the payment provider. Not counted as paid yet."}
          </Text>
        ) : null}
        {current.failure_reason ? <Field label="Reason" value={current.failure_reason} /> : null}
        <Field label="Member" value={`${current.member.full_name} · ${current.member.member_code}`} />
        <Field label="Method" value={methodText(current)} />
        {current.reference ? <Field label="Transaction reference" value={current.reference} /> : null}
        {current.provider_transaction_id ? (
          <Field label="Provider transaction" value={current.provider_transaction_id} />
        ) : null}
        <Field label="Recorded" value={formatDateTime(current.created_at)} />
        {current.verified_at ? <Field label="Verified" value={formatDateTime(current.verified_at)} /> : null}
        {current.notes ? <Field label="Notes" value={current.notes} /> : null}
        {current.method === "bank_transfer" ? (
          <Field label="Proof of transfer" value={current.has_proof ? "Uploaded (view on web)" : "None"} />
        ) : null}
        <Button
          title={`Open invoice ${current.invoice_number}`}
          variant="secondary"
          onPress={() => router.push(`/invoices/${current.invoice_id}`)}
        />
      </Card>

      {reviewable ? (
        <Card>
          <SectionTitle>Review bank transfer</SectionTitle>
          <Text style={typography.small}>
            Check the gym&apos;s bank statement for reference {current.reference}.
          </Text>
          {rejecting ? (
            <>
              <TextField
                label="Reason for rejection"
                value={reason}
                onChangeText={setReason}
                error={reasonError}
                maxLength={300}
                placeholder="e.g. Not found in bank statement"
              />
              <Button title="Confirm rejection" onPress={reject} loading={busy} />
              <Button title="Back" variant="secondary" onPress={() => setRejecting(false)} disabled={busy} />
            </>
          ) : (
            <>
              <Button title="Approve – money received" onPress={approve} loading={busy} />
              <Button title="Reject" variant="secondary" onPress={() => setRejecting(true)} disabled={busy} />
            </>
          )}
        </Card>
      ) : null}

      {current.receipt_number ? (
        <Card>
          <SectionTitle>Receipt {current.receipt_number}</SectionTitle>
          <Field label="Paid" value={formatDateTime(current.paid_at)} />
          <Field label="Amount" value={money(current.amount)} />
          {isPositive(current.refunded_amount) ? (
            <>
              <Field label="Refunded" value={money(current.refunded_amount)} />
              <Field label="Net" value={money(current.net_amount)} />
            </>
          ) : null}
          <Text style={typography.small}>
            Printable PDF receipts are available on the web dashboard.
          </Text>
        </Card>
      ) : null}

      {current.refunds.length > 0 ? (
        <Card>
          <SectionTitle>Refunds</SectionTitle>
          {current.refunds.map((refund) => (
            <View key={refund.id} style={styles.refund}>
              <Text style={typography.label}>{money(refund.amount)}</Text>
              <Text style={typography.small}>
                {formatDateTime(refund.refunded_at)}
                {refund.reference ? ` · Ref ${refund.reference}` : ""}
              </Text>
              <Text style={typography.body}>{refund.reason}</Text>
            </View>
          ))}
        </Card>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  loading: { marginTop: spacing.xxl },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  amount: { fontSize: 24, fontWeight: "700", color: colors.text },
  pending: { fontSize: 14, color: colors.warning },
  refund: { gap: 2, paddingTop: spacing.sm, borderTopWidth: 1, borderTopColor: colors.border },
});
