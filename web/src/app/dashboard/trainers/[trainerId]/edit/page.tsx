import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { EditTrainer } from "./EditTrainer";

// The trainer id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading trainer…" />}>
      <EditTrainer />
    </Suspense>
  );
}
