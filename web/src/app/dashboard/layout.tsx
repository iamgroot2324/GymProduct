import type { Metadata } from "next";

import { RequireAuth, RequireGym } from "@/lib/auth/guards";

import { DashboardShell } from "./DashboardShell";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardLayout({ children }: LayoutProps<"/dashboard">) {
  return (
    <RequireAuth>
      <RequireGym>
        <DashboardShell>{children}</DashboardShell>
      </RequireGym>
    </RequireAuth>
  );
}
