"use client";

import { describeError, hasPermission, isApiError, type Gym, type GymUpdate } from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const FIELDS: ReadonlyArray<{ name: keyof GymUpdate & keyof Gym; label: string; required?: boolean; max: number }> = [
  { name: "name", label: "Gym name", required: true, max: 150 },
  { name: "currency", label: "Currency (ISO code)", required: true, max: 3 },
  { name: "timezone", label: "Time zone (IANA)", required: true, max: 64 },
  { name: "country_code", label: "Country code", max: 2 },
  { name: "phone", label: "Phone", max: 32 },
  { name: "email", label: "Contact email", max: 320 },
  { name: "address_line1", label: "Address line 1", max: 200 },
  { name: "address_line2", label: "Address line 2", max: 200 },
  { name: "city", label: "City", max: 100 },
  { name: "state", label: "State / province", max: 100 },
  { name: "postal_code", label: "Postal code", max: 20 },
];

export default function GymSettingsPage() {
  const { activeMembership, reload } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canEdit = hasPermission(activeMembership, "gym:update");
  const gym = useApiData(canEdit ? `gym-settings:${gymId}` : null, () => api.gyms.get(gymId));

  if (!activeMembership) return null;
  if (!canEdit) return <Alert tone="warning">Your role cannot change gym settings.</Alert>;
  if (gym.error) return <Alert tone="error">{gym.error}</Alert>;
  if (!gym.data) return <FullPageSpinner label="Loading settings…" />;

  return (
    <SettingsForm
      key={gym.data.updated_at}
      gym={gym.data}
      onSaved={() => {
        gym.reload();
        void reload(); // gym name/currency also appear in the membership summary
      }}
    />
  );
}

function SettingsForm({ gym, onSaved }: { gym: Gym; onSaved: () => void }) {
  const initial = Object.fromEntries(FIELDS.map((f) => [f.name, gym[f.name] ?? ""])) as Record<string, string>;
  const [values, setValues] = useState(initial);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Send only changed fields; empty optional fields are cleared (null).
    const changes: Record<string, string | null> = {};
    for (const field of FIELDS) {
      const value = (values[field.name] ?? "").trim();
      if (value !== (initial[field.name] ?? "")) changes[field.name] = value === "" && !field.required ? null : value;
    }
    setFieldErrors({});
    setMessage(null);
    if (Object.keys(changes).length === 0) {
      setMessage({ tone: "success", text: "Nothing to save." });
      return;
    }
    setSaving(true);
    try {
      await api.gyms.update(gym.id, changes as GymUpdate);
      setMessage({ tone: "success", text: "Gym settings saved." });
      onSaved();
    } catch (error) {
      if (isApiError(error) && error.status === 422) {
        setFieldErrors(error.fieldErrors());
        setMessage({ tone: "error", text: "Please fix the highlighted fields." });
      } else {
        setMessage({ tone: "error", text: describeError(error) });
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="Gym settings" description="Profile details shown to your staff and, later, your members.">
      <form onSubmit={handleSubmit} noValidate className="space-y-5">
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        <div className="grid gap-5 sm:grid-cols-2">
          {FIELDS.map((field) => (
            <TextField
              key={field.name}
              label={field.label}
              name={field.name}
              value={values[field.name] ?? ""}
              maxLength={field.max}
              required={field.required}
              error={fieldErrors[field.name]}
              onChange={(event) => setValues((current) => ({ ...current, [field.name]: event.target.value }))}
            />
          ))}
        </div>
        <Button type="submit" loading={saving}>
          Save changes
        </Button>
      </form>
    </Card>
  );
}
