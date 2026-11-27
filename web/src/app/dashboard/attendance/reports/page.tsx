"use client";

import { formatInGymTime, hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { AttendanceHeader, VisitBars } from "@/components/attendance/AttendanceTabs";
import { DateRangeFilter, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { Alert, Card, FullPageSpinner, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { WEEKDAY_NAMES, formatHour, gymToday, shiftDate } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export default function AttendanceReportsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canReports = hasPermission(activeMembership, "attendance:reports");
  const end = gymToday(tz);
  const [range, setRange] = useState<DateRangeValue>({ from: shiftDate(end, -29), to: end });
  const invalid = !range.from || !range.to || range.to < range.from;
  const data = useApiData(canReports && !invalid ? `att-analytics:${gymId}:${range.from}:${range.to}` : null, () =>
    api.attendance.analytics(gymId, { date_from: range.from, date_to: range.to }),
  );

  if (!activeMembership) return null;
  if (!canReports) return <Alert tone="warning">Attendance analytics are available to owners and managers.</Alert>;
  const a = data.data;

  return (
    <div className="space-y-6">
      <AttendanceHeader title="Attendance analytics"
        description={`Voided visits are excluded. Hours and days use the gym's time zone (${tz}). Descriptive figures only - no predictions.`} />
      <Card><DateRangeFilter value={range} onChange={setRange} /></Card>
      {invalid && <Alert tone="warning">Choose a start and end date (end on or after start).</Alert>}
      {data.error && <Alert tone="error">{data.error}</Alert>}
      {!a && !invalid && !data.error && <FullPageSpinner label="Loading analytics…" />}
      {a && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Visits" value={a.total_visits} />
            <StatCard label="Unique visitors" value={a.unique_visitors} hint={`${a.repeat_visitors} came more than once`} />
            <StatCard label="Visits per member" value={a.average_visits_per_member.toFixed(2)}
              hint={a.average_duration_minutes !== null ? `Average stay ${a.average_duration_minutes} min` : "Average stay: no check-outs yet"} />
            <StatCard label="QR scans" value={`${a.scans_accepted} / ${a.scans_rejected}`} hint="accepted / rejected"
              tone={a.scans_rejected > 0 ? "amber" : "neutral"} />
          </div>
          <Card title="Daily visits">
            <VisitBars label="Visits per day" points={a.daily.map((p) => ({ key: p.period, label: formatDate(p.period), value: p.visits }))} />
          </Card>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="Peak hours">
              <VisitBars label="Visits by hour of day" height="h-32"
                points={a.peak_hours.map((h) => ({ key: String(h.hour), label: formatHour(h.hour), value: h.visits }))} />
            </Card>
            <Card title="Busiest weekdays">
              <ul className="space-y-2 text-sm">
                {a.weekdays.map((d) => {
                  const max = Math.max(...a.weekdays.map((x) => x.visits), 1);
                  return (
                    <li key={d.weekday} className="flex items-center gap-3">
                      <span className="w-10 text-zinc-500">{WEEKDAY_NAMES[d.weekday - 1]}</span>
                      <span className="h-3 rounded bg-emerald-500" style={{ width: `${(d.visits / max) * 70}%` }} aria-hidden="true" />
                      <span>{d.visits}</span>
                    </li>
                  );
                })}
              </ul>
            </Card>
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="Weekly">
              <Table rows={a.weekly.map((p) => [`Week of ${formatDate(p.period)}`, p.visits, p.unique_visitors])} />
            </Card>
            <Card title="Monthly">
              <Table rows={a.monthly.map((p) => [formatDate(p.period).replace(/^\d+ /, ""), p.visits, p.unique_visitors])} />
            </Card>
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="Declining attendance" description="Last 30 days at most half of the 30 days before (min. 4 earlier visits).">
              {a.declining_members.length === 0 ? <p className="text-sm text-zinc-500">None.</p> : (
                <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
                  {a.declining_members.map((m) => (
                    <li key={m.member_id} className="flex justify-between py-2">
                      <Link href={`/dashboard/members/${m.member_id}`} className={linkClass}>{m.full_name}</Link>
                      <span>{m.previous_visits} → {m.recent_visits}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Not visited recently" description="Current membership, no visit in the last 14 days.">
              {a.inactive_members.length === 0 ? <p className="text-sm text-zinc-500">None.</p> : (
                <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
                  {a.inactive_members.map((m) => (
                    <li key={m.member_id} className="flex justify-between py-2">
                      <Link href={`/dashboard/members/${m.member_id}`} className={linkClass}>{m.full_name}</Link>
                      <span className="text-zinc-500">{m.last_visit_at ? formatInGymTime(m.last_visit_at, tz, { dateOnly: true }) : "Never"}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

function Table({ rows }: { rows: (string | number)[][] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs text-zinc-500 uppercase">
          <th scope="col" className="py-1">Period</th>
          <th scope="col" className="py-1 text-right">Visits</th>
          <th scope="col" className="py-1 text-right">Unique</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
        {rows.map((row) => (
          <tr key={String(row[0])}>
            <td className="py-1.5">{row[0]}</td>
            <td className="py-1.5 text-right">{row[1]}</td>
            <td className="py-1.5 text-right">{row[2]}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
