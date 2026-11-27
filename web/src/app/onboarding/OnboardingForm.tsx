"use client";

import {
  describeError,
  isApiError,
  validateCurrency,
  validateName,
  type GymCreate,
} from "@gymnexus/api-client";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { AuthLayout } from "@/components/AuthLayout";
import { Alert, Button, FullPageSpinner, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

const COMMON_CURRENCIES = ["NPR", "INR", "USD", "EUR", "GBP", "AUD", "CAD", "AED", "SGD", "JPY"];

function timezoneOptions(): string[] {
  const zones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return Array.from(new Set(["UTC", ...zones]));
}

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function OnboardingForm() {
  const { me, reload, selectGym, logout } = useAuth();
  const router = useRouter();
  const alreadyOnboarded = Boolean(me?.organization);

  // This form only renders in the browser after the session check (see RequireAuth),
  // so reading browser time-zone data in initializers cannot cause hydration mismatches.
  const [timezones] = useState(timezoneOptions);
  const [organizationName, setOrganizationName] = useState("");
  const [gymName, setGymName] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [timezone, setTimezone] = useState(browserTimezone);
  const [countryCode, setCountryCode] = useState("");
  const [phone, setPhone] = useState("");
  const [city, setCity] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (alreadyOnboarded) router.replace("/dashboard");
  }, [alreadyOnboarded, router]);

  if (alreadyOnboarded) return <FullPageSpinner label="Opening your dashboard…" />;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const orgError = validateName(organizationName, "Organization name", 2, 150);
    const gymError = validateName(gymName, "Gym name", 2, 150);
    const currencyError = validateCurrency(currency);
    if (orgError) errors.organization_name = orgError;
    if (gymError) errors["gym.name"] = gymError;
    if (currencyError) errors["gym.currency"] = currencyError;
    if (countryCode && !/^[A-Za-z]{2}$/.test(countryCode.trim())) {
      errors["gym.country_code"] = "Use a 2-letter country code, e.g. NP or US.";
    }
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;

    const gym: GymCreate = {
      name: gymName.trim(),
      currency: currency.trim().toUpperCase(),
      timezone,
      country_code: countryCode.trim() ? countryCode.trim().toUpperCase() : null,
      phone: phone.trim() || null,
      city: city.trim() || null,
    };
    setSubmitting(true);
    try {
      const created = await api.onboarding.create({ organization_name: organizationName.trim(), gym });
      selectGym(created.gym.id);
      await reload();
      router.replace("/dashboard");
    } catch (error) {
      if (isApiError(error) && error.status === 422) setFieldErrors(error.fieldErrors());
      else setFormError(describeError(error));
      setSubmitting(false);
    }
  }

  return (
    <AuthLayout
      title="Set up your gym"
      subtitle={
        <>
          Signed in as <strong>{me?.user.email}</strong>. You&apos;ll be the owner of this gym.
        </>
      }
      footer={
        <>
          Were you invited to join an existing gym? Open the invitation link from your email instead.{" "}
          <button type="button" onClick={() => void logout()} className="font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
            Sign out
          </button>
        </>
      }
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-5">
        {formError && <Alert tone="error">{formError}</Alert>}
        <TextField
          label="Organization / business name"
          name="organization_name"
          value={organizationName}
          onChange={(event) => setOrganizationName(event.target.value)}
          error={fieldErrors.organization_name}
          hint="The company that owns the gym, e.g. Himalayan Fitness Pvt. Ltd."
          maxLength={150}
          required
        />
        <TextField
          label="Gym name"
          name="gym.name"
          value={gymName}
          onChange={(event) => setGymName(event.target.value)}
          error={fieldErrors["gym.name"]}
          hint="The location your members visit, e.g. Himalayan Fitness – Thamel."
          maxLength={150}
          required
        />
        <div className="grid gap-5 sm:grid-cols-2">
          <TextField
            label="Currency"
            name="gym.currency"
            list="currency-options"
            value={currency}
            onChange={(event) => setCurrency(event.target.value)}
            error={fieldErrors["gym.currency"]}
            maxLength={3}
            required
          />
          <datalist id="currency-options">
            {COMMON_CURRENCIES.map((code) => (
              <option key={code} value={code} />
            ))}
          </datalist>
          <TextField
            label="Country code (optional)"
            name="gym.country_code"
            value={countryCode}
            onChange={(event) => setCountryCode(event.target.value)}
            error={fieldErrors["gym.country_code"]}
            placeholder="NP"
            maxLength={2}
          />
        </div>
        <SelectField
          label="Time zone"
          name="gym.timezone"
          value={timezone}
          onChange={(event) => setTimezone(event.target.value)}
          error={fieldErrors["gym.timezone"]}
          options={timezones.map((zone) => ({ value: zone, label: zone }))}
        />
        <div className="grid gap-5 sm:grid-cols-2">
          <TextField
            label="Phone (optional)"
            name="gym.phone"
            type="tel"
            autoComplete="tel"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            error={fieldErrors["gym.phone"]}
            maxLength={32}
          />
          <TextField
            label="City (optional)"
            name="gym.city"
            value={city}
            onChange={(event) => setCity(event.target.value)}
            error={fieldErrors["gym.city"]}
            maxLength={100}
          />
        </div>
        <Button type="submit" loading={submitting} className="w-full">
          Create gym
        </Button>
      </form>
    </AuthLayout>
  );
}
