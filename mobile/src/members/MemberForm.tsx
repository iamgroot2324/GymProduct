import {
  GENDER_LABELS,
  type Gender,
  type GymMember,
  type MemberCreate,
  validateContact,
  validateEmail,
  validateMemberCode,
  validateName,
  validatePhone,
} from "@gymnexus/api-client";
import { useState } from "react";
import { Text } from "react-native";

import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { TextField } from "../components/TextField";
import { ChipPicker } from "../components/ui";
import { type FieldErrors, feedbackFromError } from "../forms";
import { typography } from "../theme";

const FIELDS = [
  "full_name",
  "email",
  "phone",
  "date_of_birth",
  "gender",
  "address",
  "emergency_contact_name",
  "emergency_contact_phone",
  "member_code",
  "notes",
  "joined_on",
] as const;

const GENDER_OPTIONS = (Object.keys(GENDER_LABELS) as Gender[]).map((value) => ({
  value,
  label: GENDER_LABELS[value],
}));

interface MemberFormProps {
  /** Existing member when editing; omitted when registering. */
  initial?: GymMember;
  canEditNotes: boolean;
  submitLabel: string;
  onSubmit: (payload: MemberCreate) => Promise<void>;
}

type Values = Record<(typeof FIELDS)[number], string>;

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
    member_code: "",
    notes: member?.notes ?? "",
    joined_on: member?.joined_on ?? "",
  };
}

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Shared by "Register member" and "Edit member". Validates with the shared rules first. */
export function MemberForm({ initial, canEditNotes, submitLabel, onSubmit }: MemberFormProps) {
  const editing = initial !== undefined;
  // Contact fields arrive as null for roles that cannot see them; never send them back.
  const contactEditable = !editing || initial.contact_visible;
  const [values, setValues] = useState<Values>(() => initialValues(initial));
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const set = (field: keyof Values) => (text: string) =>
    setValues((current) => ({ ...current, [field]: text }));

  function validate(): FieldErrors {
    const errors: FieldErrors = {};
    const name = validateName(values.full_name, "Full name");
    if (name) errors.full_name = name;
    if (contactEditable) {
      if (values.email.trim()) {
        const email = validateEmail(values.email);
        if (email) errors.email = email;
      }
      const phone = validatePhone(values.phone);
      if (phone) errors.phone = phone;
      const contact = validateContact(values.email, values.phone);
      if (contact && !errors.email && !errors.phone) errors.phone = contact;
    }
    const emergency = validatePhone(values.emergency_contact_phone);
    if (emergency) errors.emergency_contact_phone = emergency;
    if (values.date_of_birth.trim() && !DATE_PATTERN.test(values.date_of_birth.trim())) {
      errors.date_of_birth = "Use the format YYYY-MM-DD.";
    }
    if (!editing) {
      const code = validateMemberCode(values.member_code);
      if (code) errors.member_code = code;
    }
    return errors;
  }

  function payload(): MemberCreate {
    const text = (value: string) => (value.trim() ? value.trim() : null);
    const body: MemberCreate = {
      full_name: values.full_name.trim(),
      date_of_birth: text(values.date_of_birth),
      gender: (values.gender || null) as Gender | null,
      emergency_contact_name: text(values.emergency_contact_name),
      emergency_contact_phone: text(values.emergency_contact_phone),
    };
    if (contactEditable) {
      body.email = text(values.email);
      body.phone = text(values.phone);
      body.address = text(values.address);
    }
    if (canEditNotes) body.notes = text(values.notes);
    if (!editing && values.member_code.trim()) body.member_code = values.member_code.trim();
    return body;
  }

  async function handleSubmit() {
    if (submitting) return;
    const errors = validate();
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) {
      setFormError("Please fix the highlighted fields.");
      return;
    }
    setSubmitting(true);
    try {
      await onSubmit(payload());
    } catch (error) {
      const feedback = feedbackFromError(error, FIELDS);
      setFieldErrors(feedback.fieldErrors);
      setFormError(feedback.formError ?? "Please fix the highlighted fields.");
      setSubmitting(false);
    }
  }

  return (
    <>
      <ErrorBanner message={formError} />
      <TextField
        label="Full name"
        value={values.full_name}
        onChangeText={set("full_name")}
        error={fieldErrors.full_name}
        autoCapitalize="words"
        maxLength={120}
      />
      {contactEditable ? (
        <>
          <TextField
            label="Email (optional)"
            value={values.email}
            onChangeText={set("email")}
            error={fieldErrors.email}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="email-address"
          />
          <TextField
            label="Phone"
            value={values.phone}
            onChangeText={set("phone")}
            error={fieldErrors.phone}
            keyboardType="phone-pad"
            hint="An email address or a phone number is required."
            maxLength={32}
          />
          <TextField
            label="Address (optional)"
            value={values.address}
            onChangeText={set("address")}
            error={fieldErrors.address}
            maxLength={300}
          />
        </>
      ) : (
        <Text style={typography.small}>Contact details are hidden for your role.</Text>
      )}
      <TextField
        label="Date of birth (optional)"
        value={values.date_of_birth}
        onChangeText={set("date_of_birth")}
        error={fieldErrors.date_of_birth}
        placeholder="YYYY-MM-DD"
        keyboardType="numbers-and-punctuation"
        maxLength={10}
      />
      <ChipPicker
        label="Gender (optional)"
        options={GENDER_OPTIONS}
        value={(values.gender || null) as Gender | null}
        onChange={(gender) => set("gender")(values.gender === gender ? "" : gender)}
        error={fieldErrors.gender}
      />
      <TextField
        label="Emergency contact name (optional)"
        value={values.emergency_contact_name}
        onChangeText={set("emergency_contact_name")}
        error={fieldErrors.emergency_contact_name}
        maxLength={120}
      />
      <TextField
        label="Emergency contact phone (optional)"
        value={values.emergency_contact_phone}
        onChangeText={set("emergency_contact_phone")}
        error={fieldErrors.emergency_contact_phone}
        keyboardType="phone-pad"
        maxLength={32}
      />
      {!editing ? (
        <TextField
          label="Member code (optional)"
          value={values.member_code}
          onChangeText={set("member_code")}
          error={fieldErrors.member_code}
          autoCapitalize="characters"
          hint="Leave empty to generate one automatically (e.g. M00042)."
          maxLength={20}
        />
      ) : null}
      {canEditNotes ? (
        <TextField
          label="Private notes (optional)"
          value={values.notes}
          onChangeText={set("notes")}
          error={fieldErrors.notes}
          multiline
          maxLength={2000}
          hint="Visible only to owners and managers."
        />
      ) : null}
      <Button title={submitLabel} onPress={handleSubmit} loading={submitting} />
    </>
  );
}
