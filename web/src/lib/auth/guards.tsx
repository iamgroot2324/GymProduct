"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { FullPageSpinner } from "@/components/ui";

import { useAuth } from "./AuthProvider";

/**
 * Client-side route protection. This controls what the UI shows; it is not the security
 * boundary — every API endpoint independently authenticates and authorizes the request.
 */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    }
  }, [status, router, pathname]);

  if (status !== "authenticated") {
    return <FullPageSpinner label={status === "loading" ? "Checking your session…" : "Redirecting to sign in…"} />;
  }
  return <>{children}</>;
}

/** Requires an active gym membership; users without one are sent to onboarding. */
export function RequireGym({ children }: { children: ReactNode }) {
  const { activeMembership } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!activeMembership) router.replace("/onboarding");
  }, [activeMembership, router]);

  if (!activeMembership) return <FullPageSpinner label="Redirecting to onboarding…" />;
  return <>{children}</>;
}

/** For login/register pages: send already signed-in users onwards. */
export function RedirectIfAuthenticated({ to, children }: { to: string; children: ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "authenticated") router.replace(to);
  }, [status, router, to]);

  if (status === "loading") return <FullPageSpinner label="Checking your session…" />;
  if (status === "authenticated") return <FullPageSpinner label="Redirecting…" />;
  return <>{children}</>;
}
