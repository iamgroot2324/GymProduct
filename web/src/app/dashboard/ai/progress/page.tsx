"use client";

import { hasPermission, type GymMember } from "@gymnexus/api-client";
import { useState } from "react";

import { AiNotice, BulletList, ConsentRequired, ForecastChart, MemberPicker, useAiConsent } from "@/components/ai/AiShared";
import { Alert, Card, FullPageSpinner, SelectField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** Estimated progress from logged workouts, with uncertainty ranges and the data behind them. */
export default function ProgressPredictionsPage() {
  const { activeMembership } = useAuth();
  const { gymId, allowed, consent } = useAiConsent();
  const isMember = Boolean(activeMembership?.member_id) && hasPermission(activeMembership, "self:workouts");
  const isStaff = hasPermission(activeMembership, "workouts:read");
  const [member, setMember] = useState<GymMember | null>(null);
  const [horizon, setHorizon] = useState("4");
  const key = !allowed ? null : isMember ? `progress:me:${horizon}` : member ? `progress:${member.id}:${horizon}` : null;
  const prediction = useApiData(key, () =>
    isMember ? api.progress.mine(gymId, Number(horizon)) : api.progress.forMember(gymId, member?.id ?? "", Number(horizon)),
  );

  if (!activeMembership) return null;
  if (!allowed || (!isMember && !isStaff)) return <Alert tone="warning">Progress predictions are not available for your role.</Alert>;
  const p = prediction.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="text-2xl font-bold tracking-tight">Progress predictions</h1>
        <SelectField name="forecast" label="Forecast" value={horizon} onChange={(e) => setHorizon(e.target.value)}
          options={["2", "4", "8", "12"].map((w) => ({ value: w, label: `${w} weeks ahead` }))} />
      </div>
      <ConsentRequired consent={consent.data} />
      {!isMember && <Card><MemberPicker gymId={gymId} value={member} onChange={setMember} /></Card>}
      {isMember && consent.data && !consent.data.personal_data_enabled && (
        <Alert tone="info">Predictions use your workout history, so they need your permission to use personal fitness data (AI settings).</Alert>
      )}
      {prediction.loading && !p && <FullPageSpinner label="Analysing workout history…" />}
      {prediction.error && <Alert tone="error">{prediction.error}</Alert>}
      {p && (
        <>
          <AiNotice disclaimer={p.disclaimer} />
          <BulletList items={p.safety_notes} tone="warn" />
          {p.insufficient.length > 0 && (
            <Card title="Not enough data yet">
              <BulletList items={p.insufficient} tone="muted" />
            </Card>
          )}
          {p.goal_progress.length > 0 && (
            <Card title="Goal progress">
              <ul className="space-y-2 text-sm">
                {p.goal_progress.map((g) => (
                  <li key={g.metric}>
                    <span className="font-medium">{g.metric}</span>: now {g.current}{g.unit.startsWith("%") ? "%" : ""}, estimated {g.projected}
                    {g.unit.startsWith("%") ? "%" : ""} by the end of the forecast ({g.unit}). <span className="text-zinc-500">{g.explanation}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}
          {[p.consistency, p.volume, ...p.strength].filter((m) => m !== null).map((m) => (
            <Card key={m.key}>
              <ForecastChart metric={m} />
            </Card>
          ))}
          {!p.consistency && !p.volume && p.strength.length === 0 && (
            <p className="text-sm text-zinc-500">No predictions yet - keep logging workouts.</p>
          )}
        </>
      )}
    </div>
  );
}
