"use client";

import {
  ATTENDANCE_METHOD_LABELS,
  ATTENDANCE_STATUS_LABELS,
  describeError,
  formatInGymTime,
  formatVisitDuration,
  hasPermission,
  type AttendanceListParams,
  type AttendanceMethod,
  type AttendanceStatus,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { AttendanceHeader } from "@/components/attendance/AttendanceTabs";
import { DateRangeFilter, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { Alert, Badge, Button, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { ATTENDANCE_STATUS_TONES } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { inputClass, linkClass, saveBlob, selectClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 25;

export default function AttendanceHistoryPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "attendance:read");
  const canExport = hasPermission(activeMembership, "attendance:reports");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [range, setRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [status, setStatus] = useState<"" | AttendanceStatus>("");
  const [method, setMethod] = useState<"" | AttendanceMethod>("");
  const [includeVoided, setIncludeVoided] = useState(false);
  const [offset, setOffset] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const invalidRange = Boolean(range.from && range.to && range.to < range.from);
  const filters: AttendanceListParams = {
    q: q || undefined,
    date_from: range.from || undefined,
    date_to: range.to || undefined,
    status: status || undefined,
    method: method || undefined,
    include_voided: includeVoided || undefined,
  };
  const key = JSON.stringify({ ...filters, offset });
  const list = useApiData(canRead && !invalidRange ? `att-history:${gymId}:${key}` : null, () =>
    api.attendance.list(gymId, { ...filters, limit: PAGE_SIZE, offset }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include attendance.</Alert>;

  async function exportCsv() {
    setExporting(true);
    setError(null);
    try {
      saveBlob(await api.attendance.exportCsv(gymId, filters), `attendance_${range.from || "all"}_${range.to || "now"}.csv`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-6">
      <AttendanceHeader title="Attendance history" description={`Times in ${tz}. Voided visits are hidden unless you include them.`}
        actions={canExport ? <Button variant="secondary" loading={exporting} onClick={() => void exportCsv()}>Export CSV</Button> : undefined} />
      {error && <Alert tone="error">{error}</Alert>}
      <Card>
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <label className="min-w-48 flex-1 text-sm">
            <span className="sr-only">Search members</span>
            <input className={inputClass} type="search" placeholder="Search name or member code" value={search}
              onChange={(e) => setSearch(e.target.value)} />
          </label>
          <DateRangeFilter value={range} onChange={(v) => { setRange(v); setOffset(0); }} presets={false} />
          <label className="text-sm">
            <span className="sr-only">Status</span>
            <select className={selectClass} value={status} onChange={(e) => { setStatus(e.target.value as typeof status); setOffset(0); }}>
              <option value="">All statuses</option>
              {(Object.keys(ATTENDANCE_STATUS_LABELS) as AttendanceStatus[]).map((s) => (
                <option key={s} value={s}>{ATTENDANCE_STATUS_LABELS[s]}</option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            <span className="sr-only">Method</span>
            <select className={selectClass} value={method} onChange={(e) => { setMethod(e.target.value as typeof method); setOffset(0); }}>
              <option value="">QR and manual</option>
              <option value="qr">QR code</option>
              <option value="manual">Manual</option>
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4" checked={includeVoided}
              onChange={(e) => { setIncludeVoided(e.target.checked); setOffset(0); }} />
            Include voided
          </label>
        </div>
        {invalidRange && <Alert tone="warning">The end date must be on or after the start date.</Alert>}
        {list.error && <Alert tone="error">{list.error}</Alert>}
        {list.loading && !list.data ? (
          <FullPageSpinner label="Loading attendance…" />
        ) : list.data && list.data.items.length === 0 ? (
          <p className="py-10 text-center text-sm text-zinc-500">No visits match these filters.</p>
        ) : (
          list.data && (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Member</th>
                    <th scope="col" className="px-6 py-2">Check-in</th>
                    <th scope="col" className="px-6 py-2">Check-out</th>
                    <th scope="col" className="px-6 py-2">Duration</th>
                    <th scope="col" className="px-6 py-2">Method</th>
                    <th scope="col" className="px-6 py-2">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data.items.map((r) => (
                    <tr key={r.id}>
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/attendance/${r.id}`} className={linkClass}>{r.member.full_name}</Link>
                        <div className="font-mono text-xs text-zinc-500">{r.member.member_code}</div>
                      </td>
                      <td className="px-6 py-3 whitespace-nowrap">{formatInGymTime(r.check_in_at, tz)}</td>
                      <td className="px-6 py-3 whitespace-nowrap">
                        {r.check_out_at ? formatInGymTime(r.check_out_at, tz, { timeOnly: true }) : r.status === "auto_closed" ? "Not recorded" : "-"}
                      </td>
                      <td className="px-6 py-3">{formatVisitDuration(r.duration_seconds)}</td>
                      <td className="px-6 py-3">{ATTENDANCE_METHOD_LABELS[r.method]}</td>
                      <td className="px-6 py-3">
                        <Badge tone={ATTENDANCE_STATUS_TONES[r.status]}>{ATTENDANCE_STATUS_LABELS[r.status]}</Badge>
                        {r.corrected_at && <span className="ml-1 text-xs text-zinc-500">corrected</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
