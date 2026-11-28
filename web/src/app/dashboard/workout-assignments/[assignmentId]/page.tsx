import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { AssignmentDetail } from "./AssignmentDetail";

// The assignment id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading assignment…" />}>
      <AssignmentDetail />
    </Suspense>
  );
}
