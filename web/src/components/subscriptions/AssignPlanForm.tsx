"use client";

import {
  describeError,
  formatDuration,
  formatMoney,
  isApiError,
  localIsoDate,
  validateMoney,
  type MembershipPlan,
  type PlanQuote,
} from "@gymnexus/api-client";
import { useEffect, useState, type FormEvent } from "react";

import { Alert, Button, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";

/**
 * Assign a plan. The expiry date and amount shown before confirming come from the server's
 * quote endpoint, so the UI never re-implements date or money arithmetic.
 */
export function AssignPlanForm({ gymId, memberId, plans, onAssigned }: {
  gymId: string;
  memberId: string;
  plans: MembershipPlan[];
  onAssigned: () => void;
}) {
  const [planId, setPlanId] = useState(plans[0]?.id ?? "");
  const [startDate, setStartDate] = useState(localIsoDate());
  const [discount, setDiscount] = useState("0.00");
  const [quote, setQuote] = useState<PlanQuote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const discountError = validateMoney(discount, "Discount");

  useEffect(() => {
    if (!planId || !startDate || discountError) return;
    let active = true;
    const timer = setTimeout(() => {
      api.plans.quote(gymId, planId, { start_date: startDate, discount_amount: discount.trim() }).then(
        (result) => {
          if (!active) return;
          setQuote(result);
          setQuoteError(null);
        },
        (err: unknown) => {
          if (!active) return;
          setQuote(null);
          setQuoteError(describeError(err));
        },
      );
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [gymId, planId, startDate, discount, discountError]);

  if (plans.length === 0) {
    return <Alert tone="info">There are no active membership plans yet. Create one on the Plans page.</Alert>;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (discountError) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      const created = await api.members.assignPlan(gymId, memberId, {
        plan_id: planId,
        start_date: startDate,
        discount_amount: discount.trim(),
      });
      setSuccess(`${created.plan_name} assigned until ${formatDate(created.end_date)}. Payment is recorded separately.`);
      onAssigned();
    } catch (err) {
      setError(isApiError(err) ? err.message : describeError(err));
    } finally {
      setSaving(false);
    }
  }

  const selected = plans.find((plan) => plan.id === planId);
  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}
      {success && <Alert tone="success">{success}</Alert>}
      <div className="grid gap-4 sm:grid-cols-3">
        <SelectField label="Plan" name="plan_id" value={planId} onChange={(event) => setPlanId(event.target.value)}
          options={plans.map((plan) => ({
            value: plan.id,
            label: `${plan.name} — ${formatMoney(plan.price, plan.currency)} / ${formatDuration(plan.duration_value, plan.duration_unit)}`,
          }))} />
        <TextField label="Start date" name="start_date" type="date" value={startDate}
          onChange={(event) => setStartDate(event.target.value)} required />
        <TextField label={`Discount (${selected?.currency ?? ""})`} name="discount_amount" inputMode="decimal"
          value={discount} onChange={(event) => setDiscount(event.target.value)} error={discountError ?? undefined} />
      </div>
      {quoteError && <Alert tone="warning">{quoteError}</Alert>}
      {quote && !quoteError && (
        <dl className="grid gap-3 rounded-lg bg-zinc-50 p-4 text-sm sm:grid-cols-4 dark:bg-zinc-800/50">
          <div><dt className="text-zinc-500">Starts</dt><dd className="font-medium">{formatDate(quote.start_date)}</dd></div>
          <div><dt className="text-zinc-500">Expires</dt><dd className="font-medium">{formatDate(quote.end_date)}</dd></div>
          <div><dt className="text-zinc-500">Grace until</dt><dd className="font-medium">{formatDate(quote.grace_end_date)}</dd></div>
          <div>
            <dt className="text-zinc-500">Amount due</dt>
            <dd className="font-semibold">{formatMoney(quote.final_amount, quote.currency)}</dd>
          </div>
        </dl>
      )}
      <Button type="submit" loading={saving} disabled={Boolean(discountError)}>Assign plan</Button>
    </form>
  );
}
