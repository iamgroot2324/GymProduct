import type { Metadata } from "next";
import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { PaymentResultView } from "./PaymentResultView";

export const metadata: Metadata = { title: "Payment result" };

export default function PaymentResultPage() {
  return (
    <Suspense fallback={<FullPageSpinner />}>
      <PaymentResultView />
    </Suspense>
  );
}
