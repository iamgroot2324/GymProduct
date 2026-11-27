"use client";

import {
  PASSWORD_MIN_LENGTH,
  describeError,
  isApiError,
  validateEmail,
  validateName,
  validatePassword,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { AuthLayout } from "@/components/AuthLayout";
import { Alert, Button, TextField } from "@/components/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { RedirectIfAuthenticated } from "@/lib/auth/guards";
import { safeNext } from "@/lib/navigation";

export function RegisterForm() {
  const searchParams = useSearchParams();
  // New accounts continue to onboarding unless they came from an invitation link.
  const next = safeNext(searchParams.get("next"), "/onboarding");
  const { register } = useAuth();
  const router = useRouter();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState(searchParams.get("email") ?? "");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const nameError = validateName(fullName, "Full name");
    const emailError = validateEmail(email);
    const passwordError = validatePassword(password);
    if (nameError) errors.full_name = nameError;
    if (emailError) errors.email = emailError;
    if (passwordError) errors.password = passwordError;
    if (!passwordError && password !== confirm) errors.confirm = "Passwords do not match.";
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;

    setSubmitting(true);
    try {
      await register(fullName.trim(), email.trim(), password);
      router.replace(next);
    } catch (error) {
      if (isApiError(error) && error.status === 422) setFieldErrors(error.fieldErrors());
      else if (isApiError(error) && error.code === "email_already_registered") {
        setFieldErrors({ email: error.message });
      } else setFormError(describeError(error));
      setSubmitting(false);
    }
  }

  const loginHref = `/login${next !== "/onboarding" ? `?next=${encodeURIComponent(next)}` : ""}`;

  return (
    <RedirectIfAuthenticated to={next}>
      <AuthLayout
        title="Create your account"
        subtitle="Start managing your gym in minutes."
        footer={
          <>
            Already have an account?{" "}
            <Link href={loginHref} className="font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
              Sign in
            </Link>
          </>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-5">
          {formError && <Alert tone="error">{formError}</Alert>}
          <TextField
            label="Full name"
            name="full_name"
            autoComplete="name"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
            error={fieldErrors.full_name}
            maxLength={120}
            required
          />
          <TextField
            label="Email"
            name="email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            error={fieldErrors.email}
            required
          />
          <TextField
            label="Password"
            name="password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            error={fieldErrors.password}
            hint={`At least ${PASSWORD_MIN_LENGTH} characters, including a letter and a number.`}
            maxLength={128}
            required
          />
          <TextField
            label="Confirm password"
            name="confirm"
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            error={fieldErrors.confirm}
            maxLength={128}
            required
          />
          <Button type="submit" loading={submitting} className="w-full">
            Create account
          </Button>
        </form>
      </AuthLayout>
    </RedirectIfAuthenticated>
  );
}
