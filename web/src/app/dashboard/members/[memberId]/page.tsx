import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { MemberDetail } from "./MemberDetail";

// The member id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function MemberPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading member…" />}>
      <MemberDetail />
    </Suspense>
  );
}
