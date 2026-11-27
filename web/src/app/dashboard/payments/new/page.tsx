import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { NewPaymentView } from "./NewPaymentView";

// Reads ?invoice= (runtime data), so it renders behind Suspense.
export default function NewPaymentPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading…" />}>
      <NewPaymentView />
    </Suspense>
  );
}
