"use client";

import {
  describeError,
  formatDuration,
  formatMoney,
  hasPermission,
  isApiError,
  validateDuration,
  validateMoney,
  validateName,
  type DurationUnit,
  type MembershipPlan,
  type PlanCreate,
  type PlanTemplate,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const UNITS: { value: DurationUnit; label: string }[] = [
  { value: "days", label: "Days" },
  { value: "weeks", label: "Weeks" },
  { value: "months", label: "Months" },
  { value: "years", label: "Years" },
];

export default function PlansPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "plans:read");
  const canManage = hasPermission(activeMembership, "plans:manage");
  const [filter, setFilter] = useState<"all" | "active" | "inactive">("all");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<MembershipPlan | "new" | null>(null);

  const params = { q: q.trim() || undefined, is_active: filter === "all" ? undefined : filter === "active", limit: 100 };
  const plans = useApiData(canRead ? `plans:${gymId}:${JSON.stringify(params)}` : null, () => api.plans.list(gymId, params));
  const templates = useApiData(canManage ? `plan-templates:${gymId}` : null, () => api.plans.templates(gymId));

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to membership plans.</Alert>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Membership plans</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Changing a plan never alters subscriptions already sold.
          </p>
        </div>
        {canManage && editing === null && <Button onClick={() => setEditing("new")}>Create plan</Button>}
      </div>

      {editing !== null && (
        <Card title={editing === "new" ? "New plan" : `Edit ${editing.name}`}>
          <PlanForm gymId={gymId} gymCurrency={activeMembership.gym.currency} plan={editing === "new" ? undefined : editing}
            templates={templates.data ?? []}
            onDone={() => { setEditing(null); plans.reload(); }} onCancel={() => setEditing(null)} />
        </Card>
      )}

      <div className="flex flex-wrap gap-3">
        <input type="search" value={q} onChange={(event) => setQ(event.target.value)} placeholder="Search plans…"
          aria-label="Search plans"
          className="min-w-56 flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
        <select value={filter} aria-label="Plan status" onChange={(event) => setFilter(event.target.value as typeof filter)}
          className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900">
          <option value="all">All plans</option>
          <option value="active">Active</option>
          <option value="inactive">Inactive</option>
        </select>
      </div>

      {plans.error && <Alert tone="error">{plans.error}</Alert>}
      {plans.loading && !plans.data ? (
        <FullPageSpinner label="Loading plans…" />
      ) : plans.data?.items.length === 0 ? (
        <p className="py-10 text-center text-sm text-zinc-500">No plans found.</p>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {plans.data?.items.map((plan) => (
            <PlanCard key={plan.id} gymId={gymId} plan={plan} canManage={canManage}
              onEdit={() => setEditing(plan)} onChanged={plans.reload} />
          ))}
        </ul>
      )}
    </div>
  );
}

function PlanCard({ gymId, plan, canManage, onEdit, onChanged }: {
  gymId: string;
  plan: MembershipPlan;
  canManage: boolean;
  onEdit: () => void;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <li className="flex flex-col rounded-xl border border-zinc-200 bg-white p-5 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex items-start justify-between gap-2">
        <h2 className="font-semibold">{plan.name}</h2>
        <Badge tone={plan.is_active ? "green" : "neutral"}>{plan.is_active ? "Active" : "Inactive"}</Badge>
      </div>
      <p className="mt-2 text-2xl font-bold tabular-nums">{formatMoney(plan.price, plan.currency)}</p>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        per {formatDuration(plan.duration_value, plan.duration_unit)}
        {plan.grace_period_days > 0 && ` · ${plan.grace_period_days}-day grace`}
        {plan.max_visits && ` · max ${plan.max_visits} visits`}
      </p>
      {plan.description && <p className="mt-3 text-sm">{plan.description}</p>}
      {plan.benefits.length > 0 && (
        <ul className="mt-3 space-y-1 text-sm">
          {plan.benefits.map((benefit) => (
            <li key={benefit} className="flex gap-2"><span aria-hidden="true" className="text-emerald-600">✓</span>{benefit}</li>
          ))}
        </ul>
      )}
      {plan.access_restrictions && (
        <p className="mt-3 text-xs text-amber-700 dark:text-amber-400">Restrictions: {plan.access_restrictions}</p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
      {canManage && (
        <div className="mt-auto flex gap-2 pt-4">
          <Button variant="secondary" onClick={onEdit}>Edit</Button>
          <Button variant="ghost" loading={busy}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await api.plans.setActive(gymId, plan.id, !plan.is_active);
                onChanged();
              } catch (err) {
                setError(describeError(err));
              } finally {
                setBusy(false);
              }
            }}>
            {plan.is_active ? "Deactivate" : "Activate"}
          </Button>
        </div>
      )}
    </li>
  );
}

function PlanForm({ gymId, gymCurrency, plan, templates, onDone, onCancel }: {
  gymId: string;
  gymCurrency: string;
  plan?: MembershipPlan;
  templates: PlanTemplate[];
  onDone: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(plan?.name ?? "");
  const [description, setDescription] = useState(plan?.description ?? "");
  const [price, setPrice] = useState(plan?.price ?? "");
  const [currency, setCurrency] = useState(plan?.currency ?? gymCurrency);
  const [durationValue, setDurationValue] = useState(String(plan?.duration_value ?? 1));
  const [durationUnit, setDurationUnit] = useState<DurationUnit>(plan?.duration_unit ?? "months");
  const [grace, setGrace] = useState(String(plan?.grace_period_days ?? 0));
  const [maxVisits, setMaxVisits] = useState(plan?.max_visits ? String(plan.max_visits) : "");
  const [restrictions, setRestrictions] = useState(plan?.access_restrictions ?? "");
  const [benefits, setBenefits] = useState((plan?.benefits ?? []).join("\n"));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function applyTemplate(template: PlanTemplate) {
    if (!name.trim()) setName(template.name);
    setDurationValue(String(template.duration_value));
    setDurationUnit(template.duration_unit);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found: Record<string, string> = {};
    const check = (field: string, message: string | null) => { if (message) found[field] = message; };
    check("name", validateName(name, "Plan name", 1, 100));
    check("price", validateMoney(price, "Price"));
    check("duration_value", validateDuration(Number(durationValue), durationUnit));
    const graceDays = Number(grace);
    if (!Number.isInteger(graceDays) || graceDays < 0 || graceDays > 90) found.grace_period_days = "Use 0–90 days.";
    if (maxVisits && (!/^\d+$/.test(maxVisits) || Number(maxVisits) < 1)) found.max_visits = "Use a whole number of at least 1.";
    setErrors(found);
    setFormError(null);
    if (Object.keys(found).length > 0) return;

    const body: PlanCreate = {
      name: name.trim(),
      description: description.trim() || null,
      price: price.trim(),
      currency: currency.trim().toUpperCase(),
      duration_value: Number(durationValue),
      duration_unit: durationUnit,
      grace_period_days: graceDays,
      max_visits: maxVisits ? Number(maxVisits) : null,
      access_restrictions: restrictions.trim() || null,
      benefits: benefits.split("\n").map((line) => line.trim()).filter(Boolean),
    };
    setSaving(true);
    try {
      if (plan) await api.plans.update(gymId, plan.id, body);
      else await api.plans.create(gymId, body);
      onDone();
    } catch (err) {
      if (isApiError(err) && err.status === 422) {
        setErrors(err.fieldErrors());
        setFormError(err.message);
      } else {
        setFormError(describeError(err));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-5">
      {formError && <Alert tone="error">{formError}</Alert>}
      {!plan && templates.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm text-zinc-600 dark:text-zinc-400">Start from:</span>
          {templates.map((template) => (
            <Button key={template.key} variant="secondary" onClick={() => applyTemplate(template)}>{template.name}</Button>
          ))}
          <span className="text-xs text-zinc-500">or set a custom duration below.</span>
        </div>
      )}
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField label="Plan name" name="name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} maxLength={100} required />
        <div className="grid grid-cols-[1fr_6rem] gap-3">
          <TextField label="Price" name="price" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} error={errors.price} required />
          <TextField label="Currency" name="currency" value={currency} onChange={(e) => setCurrency(e.target.value)} error={errors.currency} maxLength={3} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <TextField label="Duration" name="duration_value" type="number" min={1} value={durationValue}
            onChange={(e) => setDurationValue(e.target.value)} error={errors.duration_value} />
          <SelectField label="Unit" name="duration_unit" value={durationUnit} options={UNITS}
            onChange={(e) => setDurationUnit(e.target.value as DurationUnit)} error={errors.duration_unit} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <TextField label="Grace period (days)" name="grace_period_days" type="number" min={0} max={90} value={grace}
            onChange={(e) => setGrace(e.target.value)} error={errors.grace_period_days} />
          <TextField label="Max visits (optional)" name="max_visits" type="number" min={1} value={maxVisits}
            onChange={(e) => setMaxVisits(e.target.value)} error={errors.max_visits} />
        </div>
      </div>
      <TextAreaField label="Description (optional)" name="description" value={description}
        onChange={(e) => setDescription(e.target.value)} error={errors.description} maxLength={1000} />
      <TextAreaField label="Benefits (one per line)" name="benefits" value={benefits}
        onChange={(e) => setBenefits(e.target.value)} error={errors.benefits} hint="e.g. Locker access, Free towel" />
      <TextField label="Access restrictions (optional)" name="access_restrictions" value={restrictions}
        onChange={(e) => setRestrictions(e.target.value)} error={errors.access_restrictions} maxLength={500}
        hint="e.g. Off-peak hours only (6am–4pm)" />
      <div className="flex gap-3">
        <Button type="submit" loading={saving}>{plan ? "Save plan" : "Create plan"}</Button>
        <Button variant="secondary" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
