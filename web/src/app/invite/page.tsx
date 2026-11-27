import type { Metadata } from "next";
import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { InviteView } from "./InviteView";

export const metadata: Metadata = { title: "Staff invitation" };

export default function InvitePage() {
  return (
    <Suspense fallback={<FullPageSpinner />}>
      <InviteView />
    </Suspense>
  );
}
