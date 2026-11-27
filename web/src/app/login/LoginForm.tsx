"use client";

import { describeError, isApiError, validateEmail } from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { AuthLayout } from "@/components/AuthLayout";
import { Alert, Button, TextField } from "@/components/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { RedirectIfAuthenticated } from "@/lib/auth/guards";
import { safeNext } from "@/lib/navigation";

export function LoginForm() {
  const searchParams = useSearchParams();
  const next = safeNext(searchParams.get("next"));
  const { login, connectionError } = useAuth();
  const router = useRouter();

  const [email, setEmail] = useState(searchParams.get("email") ?? "");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const emailError = validateEmail(email);
    if (emailError) errors.email = emailError;
    if (!password) errors.password = "Password is required.";
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;

    setSubmitting(true);
    try {
      await login(email.trim(), password);
      router.replace(next);
    } catch (error) {
      if (isApiError(error) && error.status === 422) setFieldErrors(error.fieldErrors());
      else if (isApiError(error) && error.status === 429) {
        setFormError("Too many sign-in attempts. Please wait a few minutes and try again.");
      } else setFormError(describeError(error));
      setSubmitting(false);
    }
  }

  const registerHref = `/register${next !== "/dashboard" ? `?next=${encodeURIComponent(next)}` : ""}`;

  return (
    <RedirectIfAuthenticated to={next}>
      <AuthLayout
        title="Sign in to GymNexus"
        subtitle="Welcome back. Manage your gym, team and members."
        footer={
          <>
            New to GymNexus?{" "}
            <Link href={registerHref} className="font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
              Create an account
            </Link>
          </>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-5">
          {connectionError && !formError && <Alert tone="warning">{connectionError}</Alert>}
          {formError && <Alert tone="error">{formError}</Alert>}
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
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            error={fieldErrors.password}
            required
          />
          <Button type="submit" loading={submitting} className="w-full">
            Sign in
          </Button>
        </form>
      </AuthLayout>
    </RedirectIfAuthenticated>
  );
}
