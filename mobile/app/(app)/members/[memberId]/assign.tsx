import {
  describeError,
  formatDuration,
  formatMoney,
  localIsoDate,
  type MembershipPlan,
  type PlanQuote,
  validateMoney,
} from "@gymnexus/api-client";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { api } from "../../../../src/auth/session";
import { Button } from "../../../../src/components/Button";
import { ErrorBanner } from "../../../../src/components/ErrorBanner";
import { Screen } from "../../../../src/components/Screen";
import { TextField } from "../../../../src/components/TextField";
import { Card, ChipPicker, EmptyState, Field, SectionTitle } from "../../../../src/components/ui";
import { feedbackFromError, type FieldErrors } from "../../../../src/forms";
import { useGym } from "../../../../src/gym/GymProvider";
import { formatDate } from "../../../../src/members/status";
import { colors, spacing, typography } from "../../../../src/theme";

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Assign a plan: pick an active plan, start date and optional discount; the expiry date and
 * amount shown come from the server's quote, so they match what will be saved.
 */
export default function AssignPlanScreen() {
  const { memberId } = useLocalSearchParams<{ memberId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const [plans, setPlans] = useState<MembershipPlan[] | null>(null);
  const [planId, setPlanId] = useState<string | null>(null);
  const [startDate, setStartDate] = useState(() => localIsoDate());
  const [discount, setDiscount] = useState("0");
  const [quote, setQuote] = useState<PlanQuote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!gymId) return;
    let active = true;
    api.plans
      .list(gymId, { is_active: true, limit: 100 })
      .then((page) => {
        if (!active) return;
        setPlans(page.items);
        setPlanId((current) => current ?? page.items[0]?.id ?? null);
      })
      .catch((loadError: unknown) => {
        if (active) setFormError(describeError(loadError));
      });
    return () => {
      active = false;
    };
  }, [gymId]);

  // Refresh the server-side quote whenever the inputs form a valid request.
  useEffect(() => {
    const inputsValid =
      gymId && planId && DATE_PATTERN.test(startDate) && validateMoney(discount || "0") === null;
    if (!inputsValid) return;
    let active = true;
    const timer = setTimeout(() => {
      api.plans
        .quote(gymId, planId, { start_date: startDate, discount_amount: discount.trim() || "0" })
        .then((result) => {
          if (!active) return;
          setQuote(result);
          setQuoteError(null);
        })
        .catch((error: unknown) => {
          if (!active) return;
          setQuote(null);
          setQuoteError(describeError(error));
        });
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [gymId, planId, startDate, discount]);

  if (!gymId || !can("subscriptions:create")) {
    return <EmptyState title="No access" message="Your role cannot assign plans." />;
  }
  if (plans === null) {
    return formError ? (
      <EmptyState title="Plans unavailable" message={formError} />
    ) : (
      <ActivityIndicator style={styles.loading} color={colors.primary} />
    );
  }
  if (plans.length === 0) {
    return <EmptyState title="No active plans" message="Create a membership plan on the web dashboard first." />;
  }
  const activeGymId = gymId;
  const selectedPlan = plans.find((plan) => plan.id === planId) ?? null;

  async function handleAssign() {
    const errors: FieldErrors = {};
    if (!DATE_PATTERN.test(startDate)) errors.start_date = "Use the format YYYY-MM-DD.";
    const discountError = validateMoney(discount || "0", "Discount");
    if (discountError) errors.discount_amount = discountError;
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0 || !planId) return;
    setSubmitting(true);
    try {
      await api.members.assignPlan(activeGymId, memberId, {
        plan_id: planId,
        start_date: startDate,
        discount_amount: discount.trim() || "0",
      });
      router.back();
    } catch (error) {
      const feedback = feedbackFromError(error, ["start_date", "discount_amount", "plan_id"]);
      setFieldErrors(feedback.fieldErrors);
      setFormError(feedback.formError);
      setSubmitting(false);
    }
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={formError} />
      <ChipPicker
        label="Plan"
        options={plans.map((plan) => ({
          value: plan.id,
          label: `${plan.name} · ${formatMoney(plan.price, plan.currency)}`,
        }))}
        value={planId}
        onChange={setPlanId}
      />
      {selectedPlan ? (
        <Text style={typography.small}>
          {formatDuration(selectedPlan.duration_value, selectedPlan.duration_unit)}
          {selectedPlan.grace_period_days > 0 ? ` · ${selectedPlan.grace_period_days}-day grace period` : ""}
        </Text>
      ) : null}
      <TextField
        label="Start date"
        value={startDate}
        onChangeText={setStartDate}
        error={fieldErrors.start_date}
        placeholder="YYYY-MM-DD"
        keyboardType="numbers-and-punctuation"
        maxLength={10}
      />
      <TextField
        label="Discount (optional)"
        value={discount}
        onChangeText={setDiscount}
        error={fieldErrors.discount_amount}
        keyboardType="decimal-pad"
        hint="Amount off the plan price, e.g. 100.00"
      />
      <Card>
        <SectionTitle>Summary</SectionTitle>
        {quote ? (
          <View style={styles.summary}>
            <Field label="Expires" value={formatDate(quote.end_date)} />
            {quote.grace_end_date !== quote.end_date ? (
              <Field label="Grace period until" value={formatDate(quote.grace_end_date)} />
            ) : null}
            <Field label="Price" value={formatMoney(quote.price, quote.currency)} />
            <Field label="Discount" value={formatMoney(quote.discount_amount, quote.currency)} />
            <Field label="Amount due" value={formatMoney(quote.final_amount, quote.currency)} />
          </View>
        ) : (
          <Text style={typography.small}>{quoteError ?? "Calculating…"}</Text>
        )}
        <Text style={typography.small}>
          The subscription is created unpaid. Payments are recorded separately.
        </Text>
      </Card>
      <Button title="Assign plan" onPress={handleAssign} loading={submitting} disabled={!quote} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  loading: { marginTop: spacing.xxl },
  summary: { gap: spacing.sm },
});
