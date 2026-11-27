"use client";

import { ROLE_LABELS, describeError, isApiError } from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { AuthLayout } from "@/components/AuthLayout";
import { Alert, Button, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const linkButton =
  "inline-flex w-full items-center justify-center rounded-md px-4 py-2 text-sm font-semibold";

export function InviteView() {
  const token = useSearchParams().get("token");
  const { status, me, reload, selectGym, logout } = useAuth();
  const router = useRouter();
  const preview = useApiData(token ? `invite:${token}` : null, () => api.invitations.preview(token ?? ""));
  const [accepting, setAccepting] = useState(false);
  const [acceptError, setAcceptError] = useState<string | null>(null);

  if (!token) {
    return (
      <AuthLayout title="Invitation link incomplete">
        <Alert tone="error">This link is missing its invitation token. Open the link from your email again.</Alert>
      </AuthLayout>
    );
  }
  if (preview.loading || status === "loading") return <FullPageSpinner label="Loading invitation…" />;
  if (preview.error || !preview.data) {
    return (
      <AuthLayout title="Invitation not found">
        <Alert tone="error">{preview.error ?? "This invitation link is invalid."}</Alert>
      </AuthLayout>
    );
  }

  const invitation = preview.data;
  const roleLabel = ROLE_LABELS[invitation.role];
  const here = `/invite?token=${encodeURIComponent(token)}`;
  const emailMatches = me?.user.email === invitation.email;

  async function accept() {
    setAccepting(true);
    setAcceptError(null);
    try {
      const result = await api.invitations.accept(token ?? "");
      selectGym(result.membership.gym.id);
      await reload();
      router.replace("/dashboard");
    } catch (error) {
      setAcceptError(isApiError(error) ? error.message : describeError(error));
      setAccepting(false);
    }
  }

  const summary = (
    <p className="text-sm text-zinc-700 dark:text-zinc-300">
      {invitation.invited_by_name ?? "A gym administrator"} invited <strong>{invitation.email}</strong> to join{" "}
      <strong>{invitation.gym.name}</strong> as a <strong>{roleLabel}</strong>.
    </p>
  );

  if (invitation.status !== "pending") {
    const messages = {
      accepted: "This invitation has already been accepted.",
      revoked: "This invitation was revoked by the gym.",
      expired: "This invitation has expired. Ask the gym to send you a new one.",
    } as const;
    return (
      <AuthLayout title={`Join ${invitation.gym.name}`}>
        <div className="space-y-4">
          {summary}
          <Alert tone="warning">{messages[invitation.status]}</Alert>
          {status === "authenticated" && (
            <Link href="/dashboard" className={`${linkButton} border border-zinc-300 dark:border-zinc-700`}>
              Go to dashboard
            </Link>
          )}
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title={`Join ${invitation.gym.name}`}
      subtitle={`Expires ${new Date(invitation.expires_at).toLocaleString()}`}
    >
      <div className="space-y-5">
        {summary}
        {acceptError && <Alert tone="error">{acceptError}</Alert>}

        {status !== "authenticated" && (
          <div className="space-y-3">
            <p className="text-sm text-zinc-600 dark:text-zinc-400">
              Sign in or create an account with <strong>{invitation.email}</strong> to accept.
            </p>
            <Link
              href={`/register?next=${encodeURIComponent(here)}&email=${encodeURIComponent(invitation.email)}`}
              className={`${linkButton} bg-emerald-600 text-white hover:bg-emerald-700`}
            >
              Create account
            </Link>
            <Link
              href={`/login?next=${encodeURIComponent(here)}&email=${encodeURIComponent(invitation.email)}`}
              className={`${linkButton} border border-zinc-300 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800`}
            >
              I already have an account
            </Link>
          </div>
        )}

        {status === "authenticated" && emailMatches && (
          <Button onClick={() => void accept()} loading={accepting} className="w-full">
            Accept invitation
          </Button>
        )}

        {status === "authenticated" && !emailMatches && (
          <div className="space-y-3">
            <Alert tone="warning">
              You&apos;re signed in as <strong>{me?.user.email}</strong>, but this invitation is for{" "}
              <strong>{invitation.email}</strong>.
            </Alert>
            <Button variant="secondary" className="w-full" onClick={() => void logout()}>
              Sign out and switch account
            </Button>
          </div>
        )}
      </div>
    </AuthLayout>
  );
}
