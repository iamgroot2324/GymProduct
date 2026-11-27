import type { Metadata } from "next";
import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { LoginForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    // LoginForm reads ?next= and ?email= (useSearchParams), so it renders behind Suspense.
    <Suspense fallback={<FullPageSpinner />}>
      <LoginForm />
    </Suspense>
  );
}
