import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { PaymentDetailView } from "./PaymentDetailView";

// The payment id is runtime data, so it is read behind Suspense.
export default function PaymentPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading payment…" />}>
      <PaymentDetailView />
    </Suspense>
  );
}
