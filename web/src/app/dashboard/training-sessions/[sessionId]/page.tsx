import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { SessionDetail } from "./SessionDetail";

// The session id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading session…" />}>
      <SessionDetail />
    </Suspense>
  );
}
