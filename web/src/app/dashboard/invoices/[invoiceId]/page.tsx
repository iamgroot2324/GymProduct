import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { InvoiceDetailView } from "./InvoiceDetailView";

// The invoice id is runtime data, so it is read behind Suspense.
export default function InvoicePage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading invoice…" />}>
      <InvoiceDetailView />
    </Suspense>
  );
}
