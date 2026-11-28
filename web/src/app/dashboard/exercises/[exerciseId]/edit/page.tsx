import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { EditExercise } from "./EditExercise";

// The exercise id is runtime data (no generateStaticParams), so it is read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading exercise…" />}>
      <EditExercise />
    </Suspense>
  );
}
