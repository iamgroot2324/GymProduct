import { Suspense } from "react";

import { FullPageSpinner } from "@/components/ui";

import { AttendanceRecordView } from "./AttendanceRecordView";

// The record id is runtime data, so it is read behind Suspense.
export default function AttendanceRecordPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading visit…" />}>
      <AttendanceRecordView />
    </Suspense>
  );
}
