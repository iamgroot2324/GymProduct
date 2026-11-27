"use client";

import {
  GENDER_LABELS,
  describeError,
  isApiError,
  validateContact,
  validateEmail,
  validateMemberCode,
  validateName,
  validatePhone,
  type Gender,
  type GymMember,
  type MemberCreate,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Button, SelectField, TextAreaField, TextField } from "@/components/ui";

type Values = Record<
  | "full_name" | "email" | "phone" | "date_of_birth" | "gender" | "address"
  | "emergency_contact_name" | "emergency_contact_phone" | "joined_on" | "member_code" | "notes",
  string
>;

const GENDER_OPTIONS = [
  { value: "", label: "Not specified" },
  ...Object.entries(GENDER_LABELS).map(([value, label]) => ({ value, label })),
];

function initialValues(member?: GymMember): Values {
  return {
    full_name: member?.full_name ?? "",
    email: member?.email ?? "",
    phone: member?.phone ?? "",
    date_of_birth: member?.date_of_birth ?? "",
    gender: member?.gender ?? "",
    address: member?.address ?? "",
    emergency_contact_name: member?.emergency_contact_name ?? "",
    emergency_contact_phone: member?.emergency_contact_phone ?? "",
    joined_on: member?.joined_on ?? "",
    member_code: "",
    notes: member?.notes ?? "",
  };
}

/**
 * Register (no `member`) or edit (`member` given) a gym member. Only changed fields are sent
 * on edit; blank optional fields are cleared (null).
 */
export function MemberForm({ member, canEditNotes, submitLabel, onSubmit, onCancel }: {
  member?: GymMember;
  canEditNotes: boolean;
  submitLabel: string;
  onSubmit: (payload: MemberCreate) => Promise<void>;
  onCancel?: () => void;
}) {
  const initial = initialValues(member);
  const [values, setValues] = useState<Values>(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Edit mode for a role that can't see contact details: don't send (and so never clear) them.
  const contactEditable = !member || member.contact_visible;

  const set = (name: keyof Values) => (event: { target: { value: string } }) =>
    setValues((current) => ({ ...current, [name]: event.target.value }));

  function validate(): Record<string, string> {
    const found: Record<string, string> = {};
    const check = (field: string, message: string | null) => {
      if (message) found[field] = message;
    };
    check("full_name", validateName(values.full_name, "Full name"));
    if (contactEditable) {
      if (values.email.trim()) check("email", validateEmail(values.email));
      check("phone", validatePhone(values.phone));
      check("phone", found.phone ? found.phone : validateContact(values.email, values.phone));
    }
    check("emergency_contact_phone", validatePhone(values.emergency_contact_phone));
    if (!member) check("member_code", validateMemberCode(values.member_code));
    return found;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    setFormError(null);
    if (Object.keys(found).length > 0) return;

    const payload: Record<string, string | null> = {};
    const fields: (keyof Values)[] = [
      "full_name", "date_of_birth", "gender", "emergency_contact_name", "emergency_contact_phone", "joined_on",
    ];
    if (contactEditable) fields.push("email", "phone", "address");
    if (canEditNotes) fields.push("notes");
    if (!member) fields.push("member_code");
    for (const field of fields) {
      const value = values[field].trim();
      if (member && value === initial[field].trim()) continue; // unchanged
      if (!member && value === "") continue; // let the server apply defaults
      payload[field] = value === "" ? null : value;
    }
    if (member && Object.keys(payload).length === 0) {
      setFormError("Nothing changed.");
      return;
    }
    setSaving(true);
    try {
      await onSubmit(payload as unknown as MemberCreate);
    } catch (error) {
      if (isApiError(error) && error.status === 422 && error.details.length > 0) {
        setErrors(error.fieldErrors());
        setFormError(error.fieldErrors()[""] ?? "Please fix the highlighted fields.");
      } else {
        setFormError(describeError(error));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-6">
      {formError && <Alert tone="error">{formError}</Alert>}
      <fieldset className="grid gap-5 sm:grid-cols-2">
        <legend className="mb-3 text-sm font-semibold text-zinc-700 dark:text-zinc-300">Personal details</legend>
        <TextField label="Full name" name="full_name" value={values.full_name} onChange={set("full_name")}
          error={errors.full_name} maxLength={120} required autoComplete="off" />
        {!member && (
          <TextField label="Member code (optional)" name="member_code" value={values.member_code}
            onChange={set("member_code")} error={errors.member_code} maxLength={20}
            hint="Leave empty to generate one (M00001, M00002, …)." />
        )}
        <TextField label="Date of birth" name="date_of_birth" type="date" value={values.date_of_birth}
          onChange={set("date_of_birth")} error={errors.date_of_birth} />
        <SelectField label="Gender" name="gender" value={values.gender}
          onChange={(event) => setValues((v) => ({ ...v, gender: event.target.value as Gender | "" }))}
          error={errors.gender} options={GENDER_OPTIONS} />
        <TextField label="Joining date" name="joined_on" type="date" value={values.joined_on}
          onChange={set("joined_on")} error={errors.joined_on} hint={member ? undefined : "Defaults to today."} />
      </fieldset>

      {contactEditable ? (
        <fieldset className="grid gap-5 sm:grid-cols-2">
          <legend className="mb-3 text-sm font-semibold text-zinc-700 dark:text-zinc-300">
            Contact <span className="font-normal text-zinc-500">(email or phone required)</span>
          </legend>
          <TextField label="Email" name="email" type="email" value={values.email} onChange={set("email")}
            error={errors.email} autoComplete="off" />
          <TextField label="Phone" name="phone" type="tel" value={values.phone} onChange={set("phone")}
            error={errors.phone} autoComplete="off" />
          <div className="sm:col-span-2">
            <TextField label="Address" name="address" value={values.address} onChange={set("address")}
              error={errors.address} maxLength={300} />
          </div>
        </fieldset>
      ) : (
        <Alert tone="info">Contact details are hidden for your role and are left unchanged.</Alert>
      )}

      <fieldset className="grid gap-5 sm:grid-cols-2">
        <legend className="mb-3 text-sm font-semibold text-zinc-700 dark:text-zinc-300">Emergency contact</legend>
        <TextField label="Name" name="emergency_contact_name" value={values.emergency_contact_name}
          onChange={set("emergency_contact_name")} error={errors.emergency_contact_name} maxLength={120} />
        <TextField label="Phone" name="emergency_contact_phone" type="tel" value={values.emergency_contact_phone}
          onChange={set("emergency_contact_phone")} error={errors.emergency_contact_phone} />
      </fieldset>

      {canEditNotes && (
        <TextAreaField label="Private staff notes" name="notes" value={values.notes} onChange={set("notes")}
          error={errors.notes} maxLength={2000} hint="Visible only to owners and managers." />
      )}

      <div className="flex flex-wrap gap-3">
        <Button type="submit" loading={saving}>{submitLabel}</Button>
        {onCancel && <Button variant="secondary" onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}
