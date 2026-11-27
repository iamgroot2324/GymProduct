import {
  describeError,
  formatMoney,
  INVOICE_STATUS_LABELS,
  type Invoice,
  type Payment,
} from "@gymnexus/api-client";
import { Stack, useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, RefreshControl, StyleSheet, Text, View } from "react-native";

import { api } from "../../../../src/auth/session";
import { Button } from "../../../../src/components/Button";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { Badge, Card, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { PaymentRow } from "../../../../src/finance/rows";
import { INVOICE_TONE, isPositive } from "../../../../src/finance/status";
import { useGym } from "../../../../src/gym/GymProvider";
import { formatDate } from "../../../../src/members/status";
import { colors, spacing, typography } from "../../../../src/theme";

/** Invoice with its snapshot details, line items, tax breakdown and payments. */
export default function InvoiceDetailScreen() {
  const { invoiceId } = useLocalSearchParams<{ invoiceId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const [invoice, setInvoice] = useState<Invoice | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const [loaded, list] = await Promise.all([
        api.invoices.get(gymId, invoiceId),
        can("payments:read") ? api.invoices.payments(gymId, invoiceId) : Promise.resolve([]),
      ]);
      setInvoice(loaded);
      setPayments(list);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [gymId, invoiceId, can]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!can("invoices:read")) {
    return <EmptyState title="No access" message="Your role cannot view invoices." />;
  }
  if (loading && !invoice) return <ActivityIndicator style={styles.loading} color={colors.primary} />;
  if (!invoice) return <EmptyState title="Invoice unavailable" message={error ?? undefined} />;

  const money = (value: string) => formatMoney(value, invoice.currency);
  const open = invoice.status !== "cancelled" && invoice.status !== "paid" && invoice.status !== "draft";
  const payable = open && isPositive(invoice.balance_due);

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
      <Stack.Screen options={{ title: invoice.invoice_number }} />
      <ErrorBanner message={error} />
      <Card>
        <View style={styles.header}>
          <Text style={styles.number} accessibilityRole="header">
            {invoice.invoice_number}
          </Text>
          <Badge label={INVOICE_STATUS_LABELS[invoice.status]} tone={INVOICE_TONE[invoice.status]} />
        </View>
        <Field label="Member" value={`${invoice.member_name} · ${invoice.member_code}`} />
        <Field label="Issued" value={formatDate(invoice.issue_date)} />
        <Field label="Due" value={formatDate(invoice.due_date)} />
        <Field label="Billed by" value={invoice.business_name} />
        {invoice.tax_id ? <Field label={invoice.tax_id_label} value={invoice.tax_id} /> : null}
        {invoice.cancellation_reason ? (
          <Field label="Cancelled" value={invoice.cancellation_reason} />
        ) : null}
      </Card>

      <Card>
        <SectionTitle>Balance</SectionTitle>
        <Row label="Total" value={money(invoice.total)} strong />
        <Row label="Paid (net of refunds)" value={money(invoice.amount_paid)} />
        <Row label="Balance due" value={money(invoice.balance_due)} strong />
        {isPositive(invoice.pending_amount) ? (
          <Text style={styles.pending}>
            {money(invoice.pending_amount)} is awaiting verification. It is not counted as paid until
            it is confirmed.
          </Text>
        ) : null}
        {payable && can("payments:record") ? (
          <Button
            title="Record cash payment"
            onPress={() => router.push(`/invoices/${invoice.id}/pay`)}
          />
        ) : null}
      </Card>

      <Card>
        <SectionTitle>Items</SectionTitle>
        {(invoice.items ?? []).map((item, index) => (
          <View key={`${item.description}-${index}`} style={styles.item}>
            <Text style={typography.body}>{item.description}</Text>
            <Text style={typography.small}>
              {item.quantity} × {money(item.unit_price)}
              {isPositive(item.discount) ? ` − ${money(item.discount)} discount` : ""}
            </Text>
            <Text style={typography.label}>{money(item.line_total)}</Text>
          </View>
        ))}
        <Row label="Subtotal" value={money(invoice.subtotal)} />
        {isPositive(invoice.discount_total) ? (
          <Row label="Discount" value={`− ${money(invoice.discount_total)}`} />
        ) : null}
        <Row label="Taxable amount" value={money(invoice.taxable_amount)} />
        <Row label={`${invoice.tax_label} (${invoice.tax_rate}%)`} value={money(invoice.tax_amount)} />
        <Row label="Total" value={money(invoice.total)} strong />
        {invoice.notes ? <Field label="Notes" value={invoice.notes} /> : null}
        <Text style={typography.small}>PDF invoices can be downloaded and printed from the web dashboard.</Text>
      </Card>

      {can("payments:read") ? (
        <Card>
          <SectionTitle>Payments</SectionTitle>
          {payments.length === 0 ? <Text style={typography.small}>No payments yet.</Text> : null}
          <View style={styles.list}>
            {payments.map((payment) => (
              <PaymentRow key={payment.id} payment={payment} />
            ))}
          </View>
        </Card>
      ) : null}
    </Screen>
  );
}

function Row({ label, value, strong = false }: { label: string; value: string; strong?: boolean }) {
  return (
    <View style={styles.row}>
      <Text style={strong ? typography.label : typography.small}>{label}</Text>
      <Text style={strong ? typography.label : typography.body}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  loading: { marginTop: spacing.xxl },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  number: { fontSize: 20, fontWeight: "700", color: colors.text },
  row: { flexDirection: "row", justifyContent: "space-between", gap: spacing.sm },
  item: { gap: 2, paddingBottom: spacing.sm, borderBottomWidth: 1, borderBottomColor: colors.border },
  pending: { fontSize: 13, color: colors.warning },
  list: { gap: spacing.sm },
});
