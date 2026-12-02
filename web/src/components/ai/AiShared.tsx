"use client";

import {
  describeError,
  hasPermission,
  type AiCitation,
  type AiConsent,
  type ForecastMetric,
  type GymMember,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { Alert, Badge, Button, TextField, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** "AI-generated" label plus the disclaimer the API returned. */
export function AiNotice({ disclaimer, children }: { disclaimer?: string | null; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start gap-2 rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200">
      <Badge tone="blue">AI-generated</Badge>
      <span className="flex-1">{disclaimer}</span>
      {children}
    </div>
  );
}

export function Citations({ citations }: { citations: AiCitation[] }) {
  if (!citations.length) return null;
  return (
    <div className="mt-2 border-t border-zinc-200 pt-2 text-xs text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
      <p className="font-medium">Sources (gym knowledge base)</p>
      <ul className="mt-1 space-y-0.5">
        {citations.map((c) => (
          <li key={c.citation}>{c.source}</li>
        ))}
      </ul>
    </div>
  );
}

export function BulletList({ items, tone }: { items: string[]; tone?: "muted" | "warn" }) {
  if (!items.length) return null;
  return (
    <ul className={cx("list-disc space-y-1 pl-5 text-sm", tone === "warn" ? "text-amber-800 dark:text-amber-300" : tone === "muted" ? "text-zinc-500" : "")}>
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

/** The signed-in user's AI consent; shows a link to the AI settings when AI is off. */
export function useAiConsent() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "ai:use");
  const consent = useApiData(allowed ? `ai-consent:${gymId}` : null, () => api.ai.consent(gymId));
  return { gymId, allowed, consent };
}

export function ConsentRequired({ consent, personal }: { consent?: AiConsent; personal?: boolean }) {
  if (!consent) return null;
  if (!consent.ai_enabled) {
    return (
      <Alert tone="warning">
        AI features are off for your account. <Link className="underline" href="/dashboard/ai">Turn them on in AI settings</Link>.
      </Alert>
    );
  }
  if (personal && !consent.personal_data_enabled) {
    return (
      <Alert tone="info">
        You have not allowed AI to use your personal fitness data, so results are general.{" "}
        <Link className="underline" href="/dashboard/ai">Change this in AI settings</Link>.
      </Alert>
    );
  }
  return null;
}

/** Search the gym's members (the API only returns members the caller may see). */
export function MemberPicker({ gymId, value, onChange }: {
  gymId: string;
  value: GymMember | null;
  onChange: (member: GymMember | null) => void;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<GymMember[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function search() {
    setBusy(true);
    setError(null);
    try {
      setResults((await api.members.list(gymId, { q: query || undefined, limit: 10 })).items);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  if (value) {
    return (
      <div className="flex items-center gap-3 text-sm">
        <span>
          Member: <span className="font-medium">{value.full_name}</span> ({value.member_code})
        </span>
        <Button variant="ghost" onClick={() => onChange(null)}>Change</Button>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void search(); }}>
        <TextField name="find-a-member" label="Find a member" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Name or member code" />
        <Button type="submit" variant="secondary" loading={busy}>Search</Button>
      </form>
      {error && <Alert tone="error">{error}</Alert>}
      {results.length > 0 && (
        <ul className="divide-y divide-zinc-200 rounded-md border border-zinc-200 text-sm dark:divide-zinc-800 dark:border-zinc-800">
          {results.map((m) => (
            <li key={m.id}>
              <button type="button" className="w-full px-3 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800" onClick={() => onChange(m)}>
                {m.full_name} <span className="text-zinc-500">({m.member_code})</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Simple horizontal-label bar chart (no chart library). */
export function BarChart({ data, format = (v) => String(v), label }: {
  data: Array<{ label: string; value: number }>;
  format?: (value: number) => string;
  label: string;
}) {
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <figure aria-label={label}>
      <div className="flex h-40 items-end gap-1">
        {data.map((d) => (
          <div key={d.label} className="flex flex-1 flex-col items-center justify-end gap-1" title={`${d.label}: ${format(d.value)}`}>
            <span className="text-[10px] text-zinc-500">{d.value ? format(d.value) : ""}</span>
            <div className="w-full rounded-t bg-emerald-500/80" style={{ height: `${(d.value / max) * 100}%`, minHeight: d.value ? 2 : 0 }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex gap-1">
        {data.map((d) => (
          <span key={d.label} className="flex-1 truncate text-center text-[10px] text-zinc-500">{d.label}</span>
        ))}
      </div>
      <figcaption className="sr-only">{label}</figcaption>
    </figure>
  );
}

const CONFIDENCE_TONES = { low: "amber", medium: "blue", high: "green" } as const;

/** History (solid) + forecast (dashed) with its heuristic uncertainty range (shaded). */
export function ForecastChart({ metric }: { metric: ForecastMetric }) {
  const points = [
    ...metric.history.map((p) => ({ x: p.period, y: p.value, low: p.value, high: p.value, future: false })),
    ...metric.forecast.map((p) => ({ x: p.period, y: p.value, low: p.low, high: p.high, future: true })),
  ];
  const lo = Math.min(...points.map((p) => p.low));
  const hi = Math.max(...points.map((p) => p.high));
  const W = 600;
  const H = 180;
  const sx = (i: number) => (points.length < 2 ? W / 2 : (i / (points.length - 1)) * (W - 20) + 10);
  const sy = (v: number) => H - 10 - ((v - lo) / (hi - lo || 1)) * (H - 20);
  const hist = points.filter((p) => !p.future);
  const firstFuture = hist.length - 1;
  const line = (from: number, to: number) =>
    points.slice(from, to).map((p, i) => `${i ? "L" : "M"}${sx(from + i).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
  const band = points
    .map((p, i) => ({ p, i }))
    .filter(({ i }) => i >= firstFuture);
  const bandPath =
    band.map(({ p, i }, k) => `${k ? "L" : "M"}${sx(i).toFixed(1)},${sy(p.high).toFixed(1)}`).join(" ") +
    " " +
    [...band].reverse().map(({ p, i }) => `L${sx(i).toFixed(1)},${sy(p.low).toFixed(1)}`).join(" ") +
    " Z";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{metric.name}</h3>
        <Badge tone={CONFIDENCE_TONES[metric.confidence]}>{metric.confidence} confidence</Badge>
        <Badge>{metric.model === "linear_trend" ? "Trend model" : "Baseline (no change)"}</Badge>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-44 w-full" role="img" aria-label={`${metric.name} history and forecast`}>
        {band.length > 1 && <path d={bandPath} className="fill-sky-200/60 dark:fill-sky-900/60" />}
        <path d={line(0, hist.length)} className="fill-none stroke-emerald-600" strokeWidth={2} />
        <path d={line(firstFuture, points.length)} className="fill-none stroke-sky-600" strokeWidth={2} strokeDasharray="6 4" />
      </svg>
      <p className="text-xs text-zinc-500">
        Solid: recorded ({metric.unit}). Dashed: estimate. Shaded: uncertainty range — {metric.range_method}
      </p>
      <p className="text-xs text-zinc-500">
        Checked on {metric.validation.points} past points: model error {metric.validation.model_mae}, simple baseline error{" "}
        {metric.validation.baseline_mae}. {metric.supporting_data}
      </p>
      <BulletList items={metric.explanation} tone="muted" />
    </div>
  );
}
