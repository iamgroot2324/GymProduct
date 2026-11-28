import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { PlanBuilder } from "./PlanBuilder";

// Route params are runtime data (no generateStaticParams), so they are read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading builder…" />}>
      <PlanBuilder />
    </Suspense>
  );
}
