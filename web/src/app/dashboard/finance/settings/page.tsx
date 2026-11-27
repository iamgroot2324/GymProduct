"use client";

import { describeError, hasPermission, type BillingSettings, type ReminderRunResult } from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/finance/FinanceTabs";
import { Alert, Button, Card, FullPageSpinner, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export default function TaxInvoiceSettingsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "finance:settings");
  const settings = useApiData(canManage ? `billing-settings:${gymId}` : null, () => api.finance.settings(gymId));
  // Kept here: the form below is re-created with the saved values after every save.
  const [saved, setSaved] = useState(false);

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Only owners and managers can change tax and invoice settings.</Alert>;

  return (
    <div className="space-y-6">
      <PageHeader title="Tax & invoice settings"
        description="Changes apply to invoices issued from now on. Issued invoices keep the details they were issued with." />
      {settings.error && <Alert tone="error">{settings.error}</Alert>}
      {saved && <Alert tone="success">Settings saved.</Alert>}
      {settings.loading && !settings.data ? (
        <FullPageSpinner label="Loading settings…" />
      ) : (
        settings.data && (
          <>
            <SettingsForm key={JSON.stringify(settings.data)} gymId={gymId} initial={settings.data}
              onEdit={() => setSaved(false)} onSaved={() => { setSaved(true); settings.reload(); }} />
            <RunReminders gymId={gymId} enabled={settings.data.reminders_enabled} />
          </>
        )
      )}
    </div>
  );
}

type Errors = Partial<Record<string, string>>;

function intInRange(value: string, min: number, max: number): boolean {
  return /^\d{1,3}$/.test(value) && Number(value) >= min && Number(value) <= max;
}

function SettingsForm({ gymId, initial, onSaved, onEdit }: {
  gymId: string;
  initial: BillingSettings;
  onSaved: () => void;
  onEdit: () => void;
}) {
  const [form, setForm] = useState({
    business_name: initial.business_name ?? "",
    business_address: initial.business_address ?? "",
    tax_id_label: initial.tax_id_label,
    tax_id: initial.tax_id ?? "",
    tax_label: initial.tax_label,
    tax_rate: initial.tax_rate,
    invoice_prefix: initial.invoice_prefix,
    receipt_prefix: initial.receipt_prefix,
    invoice_due_days: String(initial.invoice_due_days),
    invoice_footer: initial.invoice_footer ?? "",
    reminders_enabled: initial.reminders_enabled,
    email_reminders_enabled: initial.email_reminders_enabled,
    expiry_reminder_days: String(initial.expiry_reminder_days),
    due_reminder_days: String(initial.due_reminder_days),
  });
  const [errors, setErrors] = useState<Errors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function set<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    onEdit();
    setForm((current) => ({ ...current, [key]: value }));
  }

  function validate(): Errors {
    const e: Errors = {};
    if (!/^\d{1,3}(\.\d{1,2})?$/.test(form.tax_rate.trim()) || Number(form.tax_rate) > 100) {
      e.tax_rate = "Enter a percentage between 0 and 100 (up to 2 decimals).";
    }
    if (!form.tax_label.trim()) e.tax_label = "Tax label is required (e.g. VAT).";
    if (!form.tax_id_label.trim()) e.tax_id_label = "Required (e.g. PAN).";
    for (const key of ["invoice_prefix", "receipt_prefix"] as const) {
      if (!/^[A-Za-z0-9/_-]{1,12}$/.test(form[key].trim())) e[key] = "1–12 letters, digits, -, _ or /.";
    }
    if (!intInRange(form.invoice_due_days, 0, 365)) e.invoice_due_days = "Between 0 and 365 days.";
    if (!intInRange(form.expiry_reminder_days, 1, 60)) e.expiry_reminder_days = "Between 1 and 60 days.";
    if (!intInRange(form.due_reminder_days, 1, 60)) e.due_reminder_days = "Between 1 and 60 days.";
    return e;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;
    setSaving(true);
    try {
      await api.finance.updateSettings(gymId, {
        business_name: form.business_name.trim() || null,
        business_address: form.business_address.trim() || null,
        tax_id_label: form.tax_id_label.trim(),
        tax_id: form.tax_id.trim() || null,
        tax_label: form.tax_label.trim(),
        tax_rate: form.tax_rate.trim(),
        invoice_prefix: form.invoice_prefix,
        receipt_prefix: form.receipt_prefix,
        invoice_due_days: Number(form.invoice_due_days),
        invoice_footer: form.invoice_footer.trim() || null,
        reminders_enabled: form.reminders_enabled,
        email_reminders_enabled: form.email_reminders_enabled,
        expiry_reminder_days: Number(form.expiry_reminder_days),
        due_reminder_days: Number(form.due_reminder_days),
      });
      onSaved();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-6" noValidate>
      {formError && <Alert tone="error">{formError}</Alert>}
      <Card title="Business details" description="Printed on invoices and receipts.">
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label="Business name" name="business_name" value={form.business_name} maxLength={150}
            hint="Defaults to the gym name" onChange={(e) => set("business_name", e.target.value)} />
          <TextField label="Business address" name="business_address" value={form.business_address} maxLength={300}
            onChange={(e) => set("business_address", e.target.value)} />
          <TextField label="Tax ID label" name="tax_id_label" value={form.tax_id_label} maxLength={30} error={errors.tax_id_label}
            hint="e.g. PAN, VAT No." onChange={(e) => set("tax_id_label", e.target.value)} />
          <TextField label="Tax ID" name="tax_id" value={form.tax_id} maxLength={50} onChange={(e) => set("tax_id", e.target.value)} />
        </div>
      </Card>
      <Card title="Tax" description="Applied to new invoices. Set 0 if your gym does not charge tax.">
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label="Tax label" name="tax_label" value={form.tax_label} maxLength={30} error={errors.tax_label}
            onChange={(e) => set("tax_label", e.target.value)} />
          <TextField label="Tax rate (%)" name="tax_rate" value={form.tax_rate} inputMode="decimal" error={errors.tax_rate}
            onChange={(e) => set("tax_rate", e.target.value)} />
        </div>
      </Card>
      <Card title="Numbering & terms">
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField label="Invoice prefix" name="invoice_prefix" value={form.invoice_prefix} error={errors.invoice_prefix}
            hint="Numbers continue from the current sequence" onChange={(e) => set("invoice_prefix", e.target.value)} />
          <TextField label="Receipt prefix" name="receipt_prefix" value={form.receipt_prefix} error={errors.receipt_prefix}
            onChange={(e) => set("receipt_prefix", e.target.value)} />
          <TextField label="Payment due after (days)" name="invoice_due_days" value={form.invoice_due_days} inputMode="numeric"
            error={errors.invoice_due_days} onChange={(e) => set("invoice_due_days", e.target.value)} />
        </div>
        <div className="mt-4">
          <TextAreaField label="Invoice footer" name="invoice_footer" value={form.invoice_footer} rows={2} maxLength={500}
            onChange={(e) => set("invoice_footer", e.target.value)} />
        </div>
      </Card>
      <Card title="Reminders"
        description="Reminders run hourly. Staff see them under Notifications; emails go only to members whose consent is recorded.">
        <div className="space-y-3 text-sm">
          <label className="flex items-center gap-3">
            <input type="checkbox" className="h-4 w-4" checked={form.reminders_enabled}
              onChange={(e) => set("reminders_enabled", e.target.checked)} />
            Create reminders (expiring/expired memberships, due and overdue invoices, failed online payments)
          </label>
          <label className="flex items-center gap-3">
            <input type="checkbox" className="h-4 w-4" checked={form.email_reminders_enabled}
              onChange={(e) => set("email_reminders_enabled", e.target.checked)} />
            Also email members who have consented
          </label>
        </div>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <TextField label="Remind before membership expiry (days)" name="expiry_reminder_days" value={form.expiry_reminder_days} inputMode="numeric"
            error={errors.expiry_reminder_days} onChange={(e) => set("expiry_reminder_days", e.target.value)} />
          <TextField label="Remind before invoice due date (days)" name="due_reminder_days" value={form.due_reminder_days} inputMode="numeric"
            error={errors.due_reminder_days} onChange={(e) => set("due_reminder_days", e.target.value)} />
        </div>
      </Card>
      <Button type="submit" loading={saving}>Save settings</Button>
    </form>
  );
}

function RunReminders({ gymId, enabled }: { gymId: string; enabled: boolean }) {
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ReminderRunResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setRunning(true);
    setError(null);
    try {
      setResult(await api.notifications.runReminders(gymId));
    } catch (err) {
      setError(describeError(err));
    } finally {
      setRunning(false);
    }
  }

  return (
    <Card title="Run reminders now" description="Safe to run any time: a reminder is never created twice.">
      {error && <Alert tone="error">{error}</Alert>}
      {result && (
        <Alert tone="success">
          {result.disabled
            ? "Reminders are turned off for this gym."
            : `${result.created} new reminder(s); ${result.emails_sent} email(s) sent, ${result.emails_failed} failed.`}
        </Alert>
      )}
      <div className="mt-3">
        <Button variant="secondary" onClick={run} loading={running} disabled={!enabled}>Run reminders</Button>
      </div>
    </Card>
  );
}
