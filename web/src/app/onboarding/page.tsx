import type { Metadata } from "next";

import { RequireAuth } from "@/lib/auth/guards";

import { OnboardingForm } from "./OnboardingForm";

export const metadata: Metadata = { title: "Set up your gym" };

export default function OnboardingPage() {
  return (
    <RequireAuth>
      <OnboardingForm />
    </RequireAuth>
  );
}
