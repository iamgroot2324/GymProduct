"use client";

import { describeError, formatInGymTime, hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { AttendanceHeader, VisitBars } from "@/components/attendance/AttendanceTabs";
import { Alert, Button, Card, FullPageSpinner, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { gymToday, shiftDate } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { buttonLinkClass, linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export default function AttendanceTodayPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "attendance:read");
  const canCheckIn = hasPermission(activeMembership, "attendance:check_in");
  const canReports = hasPermission(activeMembership, "attendance:reports");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const today = useApiData(canRead ? `att-today:${gymId}` : null, () => api.attendance.today(gymId));
  const current = useApiData(canRead ? `att-current:${gymId}` : null, () => api.attendance.current(gymId));
  const end = gymToday(tz);
  const trend = useApiData(canReports ? `att-trend:${gymId}:${end}` : null, () =>
    api.attendance.analytics(gymId, { date_from: shiftDate(end, -13), date_to: end }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include attendance.</Alert>;

  async function checkOut(recordId: string, name: string) {
    setBusyId(recordId);
    setError(null);
    try {
      await api.attendance.checkOut(gymId, recordId);
      setNotice(`${name} checked out.`);
      current.reload();
      today.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-6">
      <AttendanceHeader title="Attendance today" description={`Times are shown in the gym's time zone (${tz}).`}
        actions={canCheckIn ? <Link href="/dashboard/attendance/scan" className={buttonLinkClass}>Scan a code</Link> : undefined} />
      {(today.error || current.error || error) && <Alert tone="error">{today.error ?? current.error ?? error}</Alert>}
      {notice && <Alert tone="success">{notice}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Check-ins today" value={today.data?.visits} />
        <StatCard label="Unique visitors today" value={today.data?.unique_visitors} />
        <StatCard label="In the gym now" value={today.data?.currently_checked_in} tone="green" />
        <StatCard label="Scans today" value={today.data ? `${today.data.scans_accepted} / ${today.data.scans_rejected}` : undefined}
          hint="accepted / rejected" tone={today.data && today.data.scans_rejected > 0 ? "amber" : "neutral"} />
      </div>
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="In the gym now" className="lg:col-span-2">
          {current.loading && !current.data ? (
            <FullPageSpinner label="Loading…" />
          ) : current.data && current.data.length === 0 ? (
            <p className="py-8 text-center text-sm text-zinc-500">Nobody is checked in.</p>
          ) : (
            <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {current.data?.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
                  <div>
                    <Link href={`/dashboard/attendance/${r.id}`} className={linkClass}>{r.member.full_name}</Link>{" "}
                    <span className="font-mono text-xs text-zinc-500">{r.member.member_code}</span>
                    <p className="text-xs text-zinc-500">
                      In since {formatInGymTime(r.check_in_at, tz, { timeOnly: true })} · {r.method === "qr" ? "QR" : "manual"}
                    </p>
                  </div>
                  {canCheckIn && (
                    <Button variant="secondary" loading={busyId === r.id} onClick={() => void checkOut(r.id, r.member.full_name)}>
                      Check out
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Last 14 days">
          {!canReports ? (
            <p className="text-sm text-zinc-500">Attendance trends are available to owners and managers.</p>
          ) : trend.error ? (
            <Alert tone="error">{trend.error}</Alert>
          ) : trend.data ? (
            <VisitBars label="Visits per day, last 14 days"
              points={trend.data.daily.map((p) => ({ key: p.period, label: formatDate(p.period), value: p.visits }))} />
          ) : (
            <FullPageSpinner label="Loading…" />
          )}
        </Card>
      </div>
    </div>
  );
}
