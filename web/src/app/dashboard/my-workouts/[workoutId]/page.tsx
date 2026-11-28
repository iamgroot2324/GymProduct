import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { WorkoutSessionView } from "./WorkoutSessionView";

// The workout id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading workout…" />}>
      <WorkoutSessionView />
    </Suspense>
  );
}
