import {
  describeError,
  formatMoney,
  type Invoice,
  isApiError,
  localIsoDate,
  newIdempotencyKey,
  validateAmount,
} from "@gymnexus/api-client";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, StyleSheet, Text } from "react-native";

import { api } from "../../../../src/auth/session";
import { Button } from "../../../../src/components/Button";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { TextField } from "../../../../src/components/TextField";
import { Card, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { feedbackFromError, type FieldErrors } from "../../../../src/forms";
import { isPositive } from "../../../../src/finance/status";
import { useGym } from "../../../../src/gym/GymProvider";
import { colors, spacing, typography } from "../../../../src/theme";

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Clear wording for the server's business-rule errors. */
function paymentErrorMessage(error: unknown): string | null {
  if (!isApiError(error)) return null;
  switch (error.code) {
    case "overpayment":
      return `${error.message} Refresh the invoice: another payment may have been recorded.`;
    case "method_disabled":
      return "Cash payments are disabled for this gym. An owner or manager can enable them in billing settings on the web dashboard.";
    default:
      return null;
  }
}

/**
 * Record a cash payment against an invoice. The amount defaults to the balance; the server
 * re-checks it (overpayment, invoice state) and the idempotency key makes a retried submit
 * (e.g. after a dropped connection) record the payment only once.
 */
export default function RecordCashPaymentScreen() {
  const { invoiceId } = useLocalSearchParams<{ invoiceId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const [invoice, setInvoice] = useState<Invoice | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [paidOn, setPaidOn] = useState(() => localIsoDate());
  const [notes, setNotes] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // One key per form: retries of the same submission are deduplicated by the server.
  const idempotencyKey = useRef(newIdempotencyKey());

  useEffect(() => {
    if (!gymId) return;
    let active = true;
    api.invoices
      .get(gymId, invoiceId)
      .then((loaded) => {
        if (!active) return;
        setInvoice(loaded);
        setAmount(loaded.balance_due);
      })
      .catch((error: unknown) => {
        if (active) setLoadError(describeError(error));
      });
    return () => {
      active = false;
    };
  }, [gymId, invoiceId]);

  if (!gymId || !can("payments:record")) {
    return <EmptyState title="No access" message="Your role cannot record payments." />;
  }
  if (!invoice) {
    return loadError ? (
      <EmptyState title="Invoice unavailable" message={loadError} />
    ) : (
      <ActivityIndicator style={styles.loading} color={colors.primary} />
    );
  }
  if (!isPositive(invoice.balance_due) || invoice.status === "cancelled") {
    return <EmptyState title="Nothing to pay" message="This invoice has no outstanding balance." />;
  }
  const activeGymId = gymId;
  const current = invoice;

  async function handleSubmit() {
    const errors: FieldErrors = {};
    const amountError = validateAmount(amount, current.balance_due);
    if (amountError) errors.amount = amountError;
    if (!DATE_PATTERN.test(paidOn)) errors.paid_on = "Use the format YYYY-MM-DD.";
    if (notes.length > 500) errors.notes = "Notes must be at most 500 characters.";
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;
    setSubmitting(true);
    try {
      const payment = await api.invoices.recordPayment(activeGymId, current.id, {
        method: "cash",
        amount: amount.trim(),
        paid_on: paidOn,
        notes: notes.trim() || null,
        idempotency_key: idempotencyKey.current,
      });
      router.replace(`/payments/${payment.id}`);
    } catch (error) {
      const specific = paymentErrorMessage(error);
      const feedback = feedbackFromError(error, ["amount", "paid_on", "notes"]);
      setFieldErrors(feedback.fieldErrors);
      setFormError(specific ?? feedback.formError);
      setSubmitting(false);
    }
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={formError} />
      <Card>
        <SectionTitle>{current.invoice_number}</SectionTitle>
        <Field label="Member" value={`${current.member_name} · ${current.member_code}`} />
        <Field label="Balance due" value={formatMoney(current.balance_due, current.currency)} />
        {isPositive(current.pending_amount) ? (
          <Text style={styles.pending}>
            {formatMoney(current.pending_amount, current.currency)} is awaiting verification and is
            reserved; the server will refuse amounts that would overpay the invoice.
          </Text>
        ) : null}
      </Card>
      <TextField
        label={`Amount received (${current.currency})`}
        value={amount}
        onChangeText={setAmount}
        error={fieldErrors.amount}
        keyboardType="decimal-pad"
        hint="Partial payments are allowed."
      />
      <TextField
        label="Received on"
        value={paidOn}
        onChangeText={setPaidOn}
        error={fieldErrors.paid_on}
        placeholder="YYYY-MM-DD"
        keyboardType="numbers-and-punctuation"
        maxLength={10}
      />
      <TextField
        label="Notes (optional)"
        value={notes}
        onChangeText={setNotes}
        error={fieldErrors.notes}
        multiline
        maxLength={500}
      />
      <Text style={typography.small}>
        A receipt number is issued when the payment is saved.
      </Text>
      <Button title="Record cash payment" onPress={handleSubmit} loading={submitting} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  loading: { marginTop: spacing.xxl },
  pending: { fontSize: 13, color: colors.warning },
});
