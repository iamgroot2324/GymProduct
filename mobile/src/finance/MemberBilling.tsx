import { describeError, type Invoice, type Payment } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { api } from "../auth/session";
import { ErrorBanner } from "../components/ErrorBanner";
import { Card, SectionTitle } from "../components/ui";
import { useGym } from "../gym/GymProvider";
import { colors, spacing, typography } from "../theme";
import { InvoiceRow, PaymentRow } from "./rows";

const LIMIT = 20;

/**
 * Billing section of a member's profile: invoices (balance and money awaiting verification
 * per subscription) and payment history. Everything comes from the API; nothing is summed
 * on the device.
 */
export function MemberBilling({ memberId }: { memberId: string }) {
  const { gymId, can } = useGym();
  const canInvoices = can("invoices:read");
  const canPayments = can("payments:read");
  const [invoices, setInvoices] = useState<Invoice[] | null>(null);
  const [payments, setPayments] = useState<Payment[] | null>(null);
  const [totals, setTotals] = useState({ invoices: 0, payments: 0 });
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!gymId) return;
    try {
      const [invoicePage, paymentPage] = await Promise.all([
        canInvoices ? api.invoices.list(gymId, { member_id: memberId, limit: LIMIT }) : null,
        canPayments ? api.payments.list(gymId, { member_id: memberId, limit: LIMIT }) : null,
      ]);
      setInvoices(invoicePage?.items ?? []);
      setPayments(paymentPage?.items ?? []);
      setTotals({ invoices: invoicePage?.total ?? 0, payments: paymentPage?.total ?? 0 });
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    }
  }, [gymId, memberId, canInvoices, canPayments]);

  // Refresh after returning from "Record payment" or a payment's detail screen.
  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  if (!canInvoices && !canPayments) return null;

  return (
    <>
      {canInvoices ? (
        <Card>
          <SectionTitle>Invoices &amp; balance</SectionTitle>
          <ErrorBanner message={error} />
          {invoices === null && !error ? <ActivityIndicator color={colors.primary} /> : null}
          {invoices?.length === 0 ? <Text style={typography.small}>No invoices yet.</Text> : null}
          <View style={styles.list}>
            {invoices?.map((invoice) => <InvoiceRow key={invoice.id} invoice={invoice} />)}
          </View>
          {totals.invoices > LIMIT ? (
            <Text style={typography.small}>Showing the latest {LIMIT} of {totals.invoices}.</Text>
          ) : null}
        </Card>
      ) : null}
      {canPayments ? (
        <Card>
          <SectionTitle>Payment history</SectionTitle>
          {!canInvoices ? <ErrorBanner message={error} /> : null}
          {payments === null && !error ? <ActivityIndicator color={colors.primary} /> : null}
          {payments?.length === 0 ? <Text style={typography.small}>No payments yet.</Text> : null}
          <View style={styles.list}>
            {payments?.map((payment) => <PaymentRow key={payment.id} payment={payment} />)}
          </View>
          {totals.payments > LIMIT ? (
            <Text style={typography.small}>Showing the latest {LIMIT} of {totals.payments}.</Text>
          ) : null}
        </Card>
      ) : null}
    </>
  );
}

const styles = StyleSheet.create({
  list: { gap: spacing.sm },
});
