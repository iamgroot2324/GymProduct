import type { Metadata } from "next";
import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";
import { RequireAuth, RequireGym } from "@/lib/auth/guards";

import { DashboardShell } from "./DashboardShell";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardLayout({ children }: LayoutProps<"/dashboard">) {
  return (
    // The guards read the current URL (runtime data on dynamic routes such as
    // /dashboard/members/[memberId]), so they render behind a Suspense boundary.
    <Suspense fallback={<FullPageSpinner />}>
      <RequireAuth>
        <RequireGym>
          <DashboardShell>{children}</DashboardShell>
        </RequireGym>
      </RequireAuth>
    </Suspense>
  );
}
