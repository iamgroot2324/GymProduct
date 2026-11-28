"use client";

import { describeError, isApiError, type Qualification, type Trainer, type TrainerCreate } from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Button, TextAreaField, TextField } from "@/components/ui";

interface QualificationRow {
  name: string;
  issuer: string;
  year: string;
  kind: "qualification" | "certification";
}

function toRows(items: Qualification[] | undefined): QualificationRow[] {
  return (items ?? []).map((q) => ({
    name: q.name,
    issuer: q.issuer ?? "",
    year: q.year ? String(q.year) : "",
    kind: q.kind ?? "certification",
  }));
}

/** Create/edit form for a trainer profile. The server validates everything again. */
export function TrainerForm({ initial, submitLabel, onSubmit, emailLocked }: {
  initial?: Trainer;
  submitLabel: string;
  emailLocked?: boolean;
  onSubmit: (body: TrainerCreate) => Promise<void>;
}) {
  const [fullName, setFullName] = useState(initial?.full_name ?? "");
  const [email, setEmail] = useState(initial?.email ?? "");
  const [phone, setPhone] = useState(initial?.phone ?? "");
  const [specializations, setSpecializations] = useState((initial?.specializations ?? []).join(", "));
  const [experience, setExperience] = useState(initial?.experience_years?.toString() ?? "");
  const [joiningDate, setJoiningDate] = useState(initial?.joining_date ?? "");
  const [bio, setBio] = useState(initial?.bio ?? "");
  const [qualifications, setQualifications] = useState<QualificationRow[]>(toRows(initial?.qualifications));
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  function updateRow(index: number, patch: Partial<QualificationRow>) {
    setQualifications((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setFieldErrors({});
    setBusy(true);
    const body: TrainerCreate = {
      full_name: fullName,
      email,
      phone: phone.trim() || null,
      specializations: specializations.split(",").map((s) => s.trim()).filter(Boolean),
      qualifications: qualifications
        .filter((q) => q.name.trim())
        .map((q) => ({
          name: q.name.trim(),
          issuer: q.issuer.trim() || null,
          year: q.year ? Number(q.year) : null,
          kind: q.kind,
        })),
      experience_years: experience === "" ? null : Number(experience),
      joining_date: joiningDate || null,
      bio: bio.trim() || null,
    };
    try {
      await onSubmit(body);
    } catch (err) {
      if (isApiError(err) && err.details) {
        const mapped: Record<string, string> = {};
        for (const detail of err.details) {
          if (detail.field) mapped[detail.field.replace(/^body\./, "").split(".")[0]] = detail.message;
        }
        setFieldErrors(mapped);
      }
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-5" noValidate>
      {error && <Alert tone="error">{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Full name" name="full_name" required value={fullName} maxLength={120}
          onChange={(e) => setFullName(e.target.value)} error={fieldErrors.full_name} />
        <TextField label="Email" name="email" type="email" required value={email} disabled={emailLocked}
          hint={emailLocked ? "Linked to the trainer's login; it cannot be changed here." : "Used for the login invitation."}
          onChange={(e) => setEmail(e.target.value)} error={fieldErrors.email} />
        <TextField label="Phone" name="phone" value={phone} onChange={(e) => setPhone(e.target.value)} error={fieldErrors.phone} />
        <TextField label="Joining date" name="joining_date" type="date" value={joiningDate}
          onChange={(e) => setJoiningDate(e.target.value)} error={fieldErrors.joining_date} />
        <TextField label="Experience (years)" name="experience_years" type="number" min={0} max={70} value={experience}
          onChange={(e) => setExperience(e.target.value)} error={fieldErrors.experience_years} />
        <TextField label="Specializations" name="specializations" value={specializations} hint="Comma separated, e.g. Strength, Mobility"
          onChange={(e) => setSpecializations(e.target.value)} error={fieldErrors.specializations} />
      </div>
      <TextAreaField label="Short biography" name="bio" rows={3} maxLength={1000} value={bio}
        onChange={(e) => setBio(e.target.value)} error={fieldErrors.bio} />

      <fieldset className="space-y-3">
        <legend className="text-sm font-medium">Qualifications and certifications</legend>
        {fieldErrors.qualifications && <Alert tone="error">{fieldErrors.qualifications}</Alert>}
        {qualifications.map((row, index) => (
          <div key={index} className="grid gap-2 sm:grid-cols-[2fr_2fr_1fr_1.5fr_auto] sm:items-end">
            <TextField label="Name" name={`qualification-${index}-name`} value={row.name} onChange={(e) => updateRow(index, { name: e.target.value })} />
            <TextField label="Issuer" name={`qualification-${index}-issuer`} value={row.issuer} onChange={(e) => updateRow(index, { issuer: e.target.value })} />
            <TextField label="Year" name={`qualification-${index}-year`} type="number" min={1950} max={2100} value={row.year}
              onChange={(e) => updateRow(index, { year: e.target.value })} />
            <label className="text-sm">
              <span className="mb-1 block font-medium">Type</span>
              <select value={row.kind}
                className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                onChange={(e) => updateRow(index, { kind: e.target.value as QualificationRow["kind"] })}>
                <option value="certification">Certification</option>
                <option value="qualification">Qualification</option>
              </select>
            </label>
            <Button variant="ghost" onClick={() => setQualifications((rows) => rows.filter((_, i) => i !== index))}>
              Remove
            </Button>
          </div>
        ))}
        <Button variant="secondary"
          onClick={() => setQualifications((rows) => [...rows, { name: "", issuer: "", year: "", kind: "certification" }])}>
          Add qualification
        </Button>
      </fieldset>

      <div className="flex justify-end">
        <Button type="submit" loading={busy}>{submitLabel}</Button>
      </div>
    </form>
  );
}

export const EMPLOYMENT_TONES = { active: "green", suspended: "amber", inactive: "neutral" } as const;
