import {
  formatMoney,
  INVOICE_STATUS_LABELS,
  type Invoice,
  type Payment,
  PAYMENT_METHOD_LABELS,
  PAYMENT_STATUS_LABELS,
} from "@gymnexus/api-client";
import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { Badge } from "../components/ui";
import { formatDate } from "../members/status";
import { colors, radius, spacing, typography } from "../theme";
import { formatDateTime, INVOICE_TONE, isPositive, PAYMENT_TONE } from "./status";

export function methodText(payment: Pick<Payment, "method" | "method_label">): string {
  return payment.method_label
    ? `${PAYMENT_METHOD_LABELS[payment.method]} (${payment.method_label})`
    : PAYMENT_METHOD_LABELS[payment.method];
}

/** Tappable invoice summary: number, status, total, balance and money awaiting verification. */
export function InvoiceRow({ invoice, showMember = false }: { invoice: Invoice; showMember?: boolean }) {
  const router = useRouter();
  const pending = isPositive(invoice.pending_amount);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Invoice ${invoice.invoice_number}, ${INVOICE_STATUS_LABELS[invoice.status]}, balance ${formatMoney(invoice.balance_due, invoice.currency)}`}
      onPress={() => router.push(`/invoices/${invoice.id}`)}
      style={({ pressed }) => [styles.row, pressed && styles.pressed]}
    >
      <View style={styles.header}>
        <Text style={typography.label}>{invoice.invoice_number}</Text>
        <Badge label={INVOICE_STATUS_LABELS[invoice.status]} tone={INVOICE_TONE[invoice.status]} />
      </View>
      {showMember ? <Text style={typography.small}>{invoice.member_name}</Text> : null}
      <Text style={typography.small}>
        Total {formatMoney(invoice.total, invoice.currency)} · Due {formatDate(invoice.due_date)}
      </Text>
      {invoice.status !== "cancelled" ? (
        <Text style={isPositive(invoice.balance_due) ? styles.balance : typography.small}>
          Balance {formatMoney(invoice.balance_due, invoice.currency)}
        </Text>
      ) : null}
      {pending ? (
        <Text style={styles.pending}>
          {formatMoney(invoice.pending_amount, invoice.currency)} awaiting verification (not yet paid)
        </Text>
      ) : null}
    </Pressable>
  );
}

export function PaymentRow({ payment, showMember = false }: { payment: Payment; showMember?: boolean }) {
  const router = useRouter();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Payment ${formatMoney(payment.amount, payment.currency)}, ${methodText(payment)}, ${PAYMENT_STATUS_LABELS[payment.status]}`}
      onPress={() => router.push(`/payments/${payment.id}`)}
      style={({ pressed }) => [styles.row, pressed && styles.pressed]}
    >
      <View style={styles.header}>
        <Text style={typography.label}>{formatMoney(payment.amount, payment.currency)}</Text>
        <Badge label={PAYMENT_STATUS_LABELS[payment.status]} tone={PAYMENT_TONE[payment.status]} />
      </View>
      {showMember ? (
        <Text style={typography.small}>
          {payment.member.full_name} · {payment.member.member_code}
        </Text>
      ) : null}
      <Text style={typography.small}>
        {methodText(payment)} · {payment.invoice_number}
        {payment.reference ? ` · Ref ${payment.reference}` : ""}
      </Text>
      <Text style={typography.small}>
        {payment.receipt_number ? `${payment.receipt_number} · ` : ""}
        {formatDateTime(payment.paid_at ?? payment.created_at)}
      </Text>
      {isPositive(payment.refunded_amount) ? (
        <Text style={typography.small}>
          Refunded {formatMoney(payment.refunded_amount, payment.currency)}
        </Text>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: {
    gap: 2,
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.md,
  },
  pressed: { backgroundColor: colors.background },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  balance: { fontSize: 14, fontWeight: "600", color: colors.danger },
  pending: { fontSize: 13, color: colors.warning },
});
