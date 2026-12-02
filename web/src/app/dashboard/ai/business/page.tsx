"use client";

import { hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { AiNotice, BarChart, BulletList, ConsentRequired, useAiConsent } from "@/components/ai/AiShared";
import { Alert, Card, FullPageSpinner, SelectField, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const month = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short" });
const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** Owners/managers: aggregated business metrics (facts) and clearly labelled estimates. */
export default function BusinessInsightsPage() {
  const { activeMembership } = useAuth();
  const { gymId, allowed, consent } = useAiConsent();
  const permitted = allowed && hasPermission(activeMembership, "ai:admin");
  const [months, setMonths] = useState("6");
  const overview = useApiData(permitted && consent.data?.ai_enabled ? `bi:${gymId}:${months}` : null, () =>
    api.business.overview(gymId, Number(months)),
  );

  if (!activeMembership) return null;
  if (!permitted) return <Alert tone="warning">Business insights are available to gym owners and managers.</Alert>;
  const o = overview.data;
  const money = (v: number) => `${o?.currency ?? ""} ${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="text-2xl font-bold tracking-tight">Business insights</h1>
        <div className="flex items-end gap-3">
          <SelectField name="period" label="Period" value={months} onChange={(e) => setMonths(e.target.value)}
            options={["3", "6", "12", "24"].map((m) => ({ value: m, label: `Last ${m} months` }))} />
          <Link className="pb-2 text-sm font-medium text-emerald-700 hover:underline dark:text-emerald-400" href="/dashboard/ai/chat?feature=business_intelligence">
            Ask a question →
          </Link>
        </div>
      </div>
      <ConsentRequired consent={consent.data} />
      {overview.loading && !o && <FullPageSpinner label="Analysing your gym…" />}
      {overview.error && <Alert tone="error">{overview.error}</Alert>}
      {o && (
        <>
          <AiNotice disclaimer={o.disclaimer} />
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Members with active membership" value={String(o.subscriptions.members_with_active_membership ?? 0)} />
            <StatCard label="Expiring in 7 / 30 days" value={`${o.subscriptions.expiring_next_7_days ?? 0} / ${o.subscriptions.expiring_next_30_days ?? 0}`} tone="amber" />
            <StatCard label="In grace period" value={String(o.subscriptions.in_grace_period ?? 0)} />
            <StatCard label="Unique visitors (30 days)" value={String(o.attendance.unique_visitors_30_days)} tone="green" />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Facts from your records"><BulletList items={o.facts} /></Card>
            <Card title="Estimates (not guarantees)">
              {o.estimates.length ? <BulletList items={o.estimates} /> : <p className="text-sm text-zinc-500">No estimates - not enough history.</p>}
              {o.insufficient.length > 0 && <div className="mt-3"><BulletList items={o.insufficient} tone="muted" /></div>}
            </Card>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Collected revenue by month">
              <BarChart label="Revenue by month" data={o.revenue_by_month.map((r) => ({ label: month(r.period), value: Number(r.collected) }))} format={money} />
            </Card>
            <Card title="New members by month">
              <BarChart label="New members" data={o.members.new_by_month.map((r) => ({ label: month(r.period), value: r.new_members }))} />
            </Card>
            <Card title="Visits per week (12 weeks)">
              <BarChart label="Weekly visits" data={o.attendance.visits_by_week.map((r) => ({ label: day(r.week), value: r.visits }))} />
            </Card>
            <Card title="Check-ins by hour (90 days)">
              <BarChart label="Check-ins by hour" data={o.attendance.check_ins_by_hour_90_days.filter((h) => h.hour >= 5 && h.hour <= 22).map((h) => ({ label: String(h.hour), value: h.check_ins }))} />
            </Card>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Renewals">
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-zinc-500"><tr><th className="py-1">Month</th><th>Ended</th><th>Renewed</th><th>Rate</th></tr></thead>
                <tbody>
                  {o.renewals_by_month.map((r) => (
                    <tr key={r.period}><td className="py-1">{month(r.period)}</td><td>{r.ended}</td><td>{r.renewed}</td><td>{r.renewal_rate_pct === null ? "—" : `${r.renewal_rate_pct}%`}</td></tr>
                  ))}
                </tbody>
              </table>
            </Card>
            <Card title="Payment methods (90 days)">
              {o.payment_methods_90_days.length === 0 ? <p className="text-sm text-zinc-500">No collected payments.</p> : (
                <ul className="space-y-1 text-sm">
                  {o.payment_methods_90_days.map((m) => (
                    <li key={m.method}>{m.method.replace("_", " ")}: {m.payments} payments · {o.currency} {m.collected}</li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
          <Card title="Trainer workload">
            {o.trainers.length === 0 ? <p className="text-sm text-zinc-500">No active trainers.</p> : (
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-zinc-500"><tr><th className="py-1">Trainer</th><th>Active members</th><th>Sessions done (30 d)</th><th>Scheduled (7 d)</th></tr></thead>
                <tbody>
                  {o.trainers.map((t) => (
                    <tr key={t.trainer_id}><td className="py-1">{t.trainer}</td><td>{t.active_members}</td><td>{t.sessions_completed_30_days}</td><td>{t.sessions_scheduled_next_7_days}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
