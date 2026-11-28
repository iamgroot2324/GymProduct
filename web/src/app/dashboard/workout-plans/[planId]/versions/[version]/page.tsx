import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { VersionView } from "./VersionView";

// Route params are runtime data (no generateStaticParams), so they are read behind Suspense.
export default function Page() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading version…" />}>
      <VersionView />
    </Suspense>
  );
}
