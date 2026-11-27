"use client";

import {
  describeError,
  hasPermission,
  PAYMENT_METHOD_LABELS,
  type BillingSettings,
  type GatewayStatus,
  type PaymentMethod,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/finance/FinanceTabs";
import { Alert, Badge, Button, Card, FullPageSpinner, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const METHODS: PaymentMethod[] = ["cash", "bank_transfer", "esewa", "khalti", "other"];

export default function PaymentMethodsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "finance:settings");
  const [saved, setSaved] = useState(false);
  const data = useApiData(canManage ? `payment-methods:${gymId}` : null, async () => {
    const [settings, gateways] = await Promise.all([api.finance.settings(gymId), api.finance.gateways(gymId)]);
    return { settings, gateways };
  });

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Only owners and managers can configure payment methods.</Alert>;

  return (
    <div className="space-y-6">
      <PageHeader title="Payment methods"
        description="Choose which payment methods this gym accepts and check the online payment providers." />
      {data.error && <Alert tone="error">{data.error}</Alert>}
      {saved && <Alert tone="success">Payment methods saved.</Alert>}
      {data.loading && !data.data ? (
        <FullPageSpinner label="Loading payment settings…" />
      ) : (
        data.data && (
          <>
            <GatewayCards gateways={data.data.gateways} />
            <MethodsForm key={JSON.stringify(data.data.settings)} gymId={gymId}
              settings={data.data.settings} gateways={data.data.gateways}
              onEdit={() => setSaved(false)} onSaved={() => { setSaved(true); data.reload(); }} />
          </>
        )
      )}
    </div>
  );
}

function GatewayCards({ gateways }: { gateways: GatewayStatus[] }) {
  return (
    <Card title="Online payment providers"
      description="Provider credentials are server settings (environment variables) and are never shown in the browser or sent to it.">
      <div className="grid gap-4 sm:grid-cols-2">
        {gateways.map((gateway) => (
          <div key={gateway.provider} className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
            <div className="flex items-center justify-between gap-2">
              <h3 className="font-semibold">{PAYMENT_METHOD_LABELS[gateway.provider]}</h3>
              <Badge tone={gateway.configured ? "green" : "neutral"}>
                {gateway.configured ? "Configured" : "Not configured"}
              </Badge>
            </div>
            <dl className="mt-3 space-y-1 text-sm text-zinc-600 dark:text-zinc-400">
              <div className="flex justify-between"><dt>Environment</dt>
                <dd className="font-medium">{gateway.environment === "sandbox" ? "Sandbox (test payments only)" : "Production"}</dd></div>
              <div className="flex justify-between"><dt>Accepted by this gym</dt>
                <dd className="font-medium">{gateway.enabled_for_gym ? "Yes" : "No"}</dd></div>
            </dl>
            {!gateway.configured && (
              <p className="mt-3 text-xs text-zinc-500">
                Ask your administrator to set the {gateway.provider === "esewa" ? "ESEWA_PRODUCT_CODE and ESEWA_SECRET_KEY" : "KHALTI_SECRET_KEY"} server variables.{" "}
                <a href={gateway.documentation} target="_blank" rel="noreferrer" className="underline">Provider documentation</a>
              </p>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
}

function MethodsForm({ gymId, settings, gateways, onSaved, onEdit }: {
  gymId: string;
  settings: BillingSettings;
  gateways: GatewayStatus[];
  onSaved: () => void;
  onEdit: () => void;
}) {
  const [enabled, setEnabled] = useState<PaymentMethod[]>(settings.enabled_methods);
  const [labels, setLabels] = useState(settings.other_method_labels.join(", "));
  const [bankDetails, setBankDetails] = useState(settings.bank_details ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const configured = (method: PaymentMethod) =>
    method !== "esewa" && method !== "khalti" ? true : Boolean(gateways.find((g) => g.provider === method)?.configured);

  function toggle(method: PaymentMethod) {
    onEdit();
    setEnabled((current) => (current.includes(method) ? current.filter((m) => m !== method) : [...current, method]));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    onEdit();
    const otherLabels = labels.split(",").map((l) => l.trim()).filter(Boolean);
    if (enabled.length === 0) return setError("Enable at least one payment method.");
    if (enabled.includes("other") && otherLabels.length === 0) {
      return setError("Add at least one label (e.g. Card terminal) to accept “Other” payments.");
    }
    setSaving(true);
    try {
      await api.finance.updateSettings(gymId, {
        enabled_methods: enabled,
        other_method_labels: otherLabels,
        bank_details: bankDetails.trim() || null,
      });
      onSaved();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="Accepted methods">
      <form onSubmit={submit} className="space-y-5">
        {error && <Alert tone="error">{error}</Alert>}
        <fieldset className="space-y-2">
          <legend className="sr-only">Payment methods</legend>
          {METHODS.map((method) => (
            <label key={method} className="flex items-start gap-3 text-sm">
              <input type="checkbox" className="mt-0.5 h-4 w-4" checked={enabled.includes(method)}
                onChange={() => toggle(method)} />
              <span>
                <span className="font-medium">{PAYMENT_METHOD_LABELS[method]}</span>
                {method === "bank_transfer" && <span className="block text-zinc-500">Recorded as pending until staff verify the reference.</span>}
                {(method === "esewa" || method === "khalti") && !configured(method) && (
                  <span className="block text-amber-700 dark:text-amber-400">Not configured on the server; checkouts will be refused until it is.</span>
                )}
              </span>
            </label>
          ))}
        </fieldset>
        <TextField label="Labels for “Other” payments" name="other_method_labels" value={labels} onChange={(e) => { setLabels(e.target.value); onEdit(); }}
          hint="Comma separated, e.g. Card terminal, Cheque" maxLength={400} />
        <TextAreaField label="Bank details (shown on invoices)" name="bank_details" value={bankDetails} rows={3} maxLength={500}
          onChange={(e) => { setBankDetails(e.target.value); onEdit(); }} />
        <Button type="submit" loading={saving}>Save payment methods</Button>
      </form>
    </Card>
  );
}
