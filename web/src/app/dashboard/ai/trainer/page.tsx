"use client";

import {
  describeError,
  hasPermission,
  type PlanContentInput,
  type PlanDraftSuggestion,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { AiNotice, BulletList, ConsentRequired, useAiConsent } from "@/components/ai/AiShared";
import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

/** Trainers (linked members only), owners and managers: reports, summaries, plan drafts. */
export default function TrainerAssistantPage() {
  const { activeMembership } = useAuth();
  const { gymId, allowed, consent } = useAiConsent();
  const permitted = allowed && hasPermission(activeMembership, "workouts:read") && ["owner", "manager", "trainer"].includes(activeMembership?.role ?? "");
  const roster = useApiData(permitted && consent.data?.ai_enabled ? `ta-report:${gymId}` : null, () => api.trainerAssistant.report(gymId));
  const [selected, setSelected] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!permitted) return <Alert tone="warning">The AI Trainer Assistant is for trainers, managers and owners.</Alert>;
  const r = roster.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold tracking-tight">AI Trainer Assistant</h1>
        <Link className="text-sm font-medium text-emerald-700 hover:underline dark:text-emerald-400" href="/dashboard/ai/chat?feature=trainer_assistant">
          Ask a training question →
        </Link>
      </div>
      <ConsentRequired consent={consent.data} />
      {roster.loading && !r && <FullPageSpinner label="Building your report…" />}
      {roster.error && <Alert tone="error">{roster.error}</Alert>}
      {r && (
        <Card title="Member report" description={`Generated for ${formatDate(r.generated_for)}`}>
          <AiNotice disclaimer={r.disclaimer} />
          <div className="mt-3"><BulletList items={r.summary} /></div>
          {r.members.length === 0 ? (
            <p className="mt-3 text-sm text-zinc-500">No members in scope{activeMembership.role === "trainer" ? " - ask a manager to link members to you" : ""}.</p>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-zinc-500">
                  <tr><th className="py-2">Member</th><th>Workouts (4 wk)</th><th>Adherence</th><th>Last workout</th><th>Flags</th><th /></tr>
                </thead>
                <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                  {r.members.map((m) => (
                    <tr key={m.member_id}>
                      <td className="py-2 font-medium">{m.name}</td>
                      {m.facts ? (
                        <>
                          <td>{m.facts.workouts_last_28}{m.facts.planned_last_28 ? ` / ${m.facts.planned_last_28}` : ""}</td>
                          <td>{m.facts.adherence_pct !== null ? `${m.facts.adherence_pct}%` : "—"}</td>
                          <td>{formatDate(m.facts.last_workout)}</td>
                          <td className="text-xs text-amber-700 dark:text-amber-400">{m.facts.flags.join(" ")}</td>
                          <td><Button variant="ghost" onClick={() => setSelected(m.member_id)}>Summary</Button></td>
                        </>
                      ) : (
                        <td colSpan={5} className="text-xs text-zinc-500">Member has not allowed AI use of their workout data.</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
      {selected && <MemberSummary gymId={gymId} memberId={selected} />}
      <PlanDrafter gymId={gymId} memberId={selected} memberName={r?.members.find((m) => m.member_id === selected)?.name ?? null} />
    </div>
  );
}

function MemberSummary({ gymId, memberId }: { gymId: string; memberId: string }) {
  const summary = useApiData(`ta-summary:${memberId}`, () => api.trainerAssistant.memberSummary(gymId, memberId));
  if (summary.loading && !summary.data) return <FullPageSpinner label="Summarising…" />;
  if (summary.error) return <Alert tone="error">{summary.error}</Alert>;
  const s = summary.data;
  if (!s) return null;
  return (
    <Card title={`${s.name}: progress summary`}>
      <AiNotice disclaimer={s.disclaimer} />
      <div className="mt-3 grid gap-4 md:grid-cols-2">
        <div>
          <p className="text-sm font-medium">From the records</p>
          <BulletList items={s.narrative} />
          <p className="mt-3 text-sm font-medium">Weekly completed workouts</p>
          <p className="text-xs text-zinc-500">
            {s.facts.weekly_completed.map((w) => `${formatDate(w.week)}: ${w.completed}${w.planned ? `/${w.planned}` : ""}`).join(" · ")}
          </p>
          {s.progress.insufficient.length > 0 && <div className="mt-3"><BulletList items={s.progress.insufficient} tone="muted" /></div>}
        </div>
        <div>
          <p className="text-sm font-medium">Suggestions for your review</p>
          <ul className="mt-1 space-y-2 text-sm">
            {s.suggestions.map((x) => (
              <li key={x.suggestion}>
                {x.suggestion}
                <span className="block text-xs text-zinc-500">Evidence: {x.evidence}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Card>
  );
}

function PlanDrafter({ gymId, memberId, memberName }: { gymId: string; memberId: string | null; memberName: string | null }) {
  const [form, setForm] = useState({ goal: "general_fitness", level: "beginner", days: "3", minutes: "60", weeks: "8", forMember: false });
  const [draft, setDraft] = useState<PlanDraftSuggestion | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function suggest() {
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      setDraft(
        await api.trainerAssistant.suggestPlan(
          gymId,
          { goal: form.goal, experience_level: form.level, days_per_week: Number(form.days), minutes: Number(form.minutes), duration_weeks: Number(form.weeks) },
          form.forMember && memberId ? memberId : undefined,
        ),
      );
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveDraft() {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const plan = await api.workoutPlans.create(gymId, draft.plan as unknown as PlanContentInput);
      setSaved(plan.id);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Draft a workout plan" description="The assistant drafts; you review, edit and publish in the plan builder.">
      <form className="grid gap-3 sm:grid-cols-3" onSubmit={(e) => { e.preventDefault(); void suggest(); }}>
        <SelectField name="goal" label="Goal" value={form.goal} onChange={(e) => setForm({ ...form, goal: e.target.value })}
          options={["general_fitness", "muscle_building", "strength", "weight_management", "endurance"].map((g) => ({ value: g, label: g.replace(/_/g, " ") }))} />
        <SelectField name="level" label="Level" value={form.level} onChange={(e) => setForm({ ...form, level: e.target.value })}
          options={["beginner", "intermediate", "advanced"].map((v) => ({ value: v, label: v }))} />
        <TextField name="days-per-week" label="Days per week" type="number" min={1} max={6} value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })} />
        <TextField name="minutes-per-session" label="Minutes per session" type="number" min={20} max={120} value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })} />
        <TextField name="duration-weeks" label="Duration (weeks)" type="number" min={1} max={52} value={form.weeks} onChange={(e) => setForm({ ...form, weeks: e.target.value })} />
        {memberId && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.forMember} onChange={(e) => setForm({ ...form, forMember: e.target.checked })} />
            Tailor to {memberName ?? "selected member"} (restrictions, consented history)
          </label>
        )}
        <div className="sm:col-span-3"><Button type="submit" loading={busy}>Draft plan</Button></div>
      </form>
      {error && <div className="mt-3"><Alert tone="error">{error}</Alert></div>}
      {draft && (
        <div className="mt-4 space-y-3">
          <AiNotice disclaimer={draft.disclaimer}><Badge tone="amber">Requires your review</Badge></AiNotice>
          <p className="font-medium">{draft.plan.name}</p>
          <BulletList items={draft.reasons} tone="muted" />
          {draft.plan.days.map((d) => (
            <div key={d.title} className="text-sm">
              <p className="font-medium">{d.title}</p>
              <p className="text-xs text-zinc-500">{d.items.length} exercises · {d.items.map((i) => `${i.sets}×${i.reps_min ?? ""}${i.reps_max ? `-${i.reps_max}` : ""}${i.duration_seconds ? `${i.duration_seconds / 60} min` : ""}`).join(", ")}</p>
            </div>
          ))}
          {saved ? (
            <Alert tone="success">
              Saved as a draft plan. <Link className="underline" href={`/dashboard/workout-plans/${saved}`}>Open it in the plan builder</Link> to review and publish.
            </Alert>
          ) : (
            <Button variant="secondary" loading={busy} onClick={() => void saveDraft()}>Save as draft plan</Button>
          )}
        </div>
      )}
    </Card>
  );
}
