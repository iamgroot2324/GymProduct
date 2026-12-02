"use client";

import {
  describeError,
  hasPermission,
  type ExerciseAlternatives,
  type GymMember,
  type RecommendationInput,
  type WorkoutRecommendation,
} from "@gymnexus/api-client";
import { useState } from "react";

import { AiNotice, BulletList, ConsentRequired, MemberPicker, useAiConsent } from "@/components/ai/AiShared";
import { Alert, Badge, Button, Card, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

const GOALS = ["", "general_fitness", "muscle_building", "strength", "weight_management", "endurance", "rehabilitation_support"];
const FOCUS = ["", "legs", "chest", "back", "shoulders", "arms", "core", "full_body"];
const opt = (values: string[], empty: string) => values.map((v) => ({ value: v, label: v ? v.replace(/_/g, " ") : empty }));

/** Members: their own recommendation. Staff: for a member they may coach (server-checked). */
export default function RecommendationsPage() {
  const { activeMembership } = useAuth();
  const { gymId, allowed, consent } = useAiConsent();
  const isMember = Boolean(activeMembership?.member_id) && hasPermission(activeMembership, "self:workouts");
  const isStaff = hasPermission(activeMembership, "workouts:read");
  const [member, setMember] = useState<GymMember | null>(null);
  const [form, setForm] = useState({ goal: "", experience_level: "", minutes: "45", focus: "", equipment: "", current_pain: false });
  const [result, setResult] = useState<WorkoutRecommendation | null>(null);
  const [alts, setAlts] = useState<ExerciseAlternatives | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!activeMembership) return null;
  if (!allowed || (!isMember && !isStaff)) return <Alert tone="warning">Workout recommendations are not available for your role.</Alert>;
  const equipment = form.equipment.trim() ? form.equipment.split(",").map((s) => s.trim()).filter(Boolean) : null;

  async function run() {
    setBusy(true);
    setError(null);
    setAlts(null);
    const body: RecommendationInput = {
      goal: form.goal || null,
      experience_level: (form.experience_level || null) as RecommendationInput["experience_level"],
      minutes: Number(form.minutes),
      focus: form.focus || null,
      available_equipment: equipment,
      current_pain: form.current_pain,
    };
    try {
      setResult(isMember ? await api.recommendations.mine(gymId, body) : await api.recommendations.forMember(gymId, member?.id ?? "", body));
    } catch (err) {
      setError(describeError(err));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  async function alternatives(exerciseId: string) {
    setError(null);
    try {
      setAlts(await api.recommendations.myAlternatives(gymId, exerciseId, equipment));
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Workout recommendations</h1>
      <ConsentRequired consent={consent.data} personal={isMember} />
      <Card title="What do you want to train?">
        {!isMember && <MemberPicker gymId={gymId} value={member} onChange={setMember} />}
        <form className="mt-3 grid gap-3 sm:grid-cols-3" onSubmit={(e) => { e.preventDefault(); void run(); }}>
          <SelectField name="goal" label="Goal" value={form.goal} onChange={(e) => setForm({ ...form, goal: e.target.value })} options={opt(GOALS, "From plan / general")} />
          <SelectField name="experience" label="Experience" value={form.experience_level} onChange={(e) => setForm({ ...form, experience_level: e.target.value })} options={opt(["", "beginner", "intermediate", "advanced"], "From plan / beginner")} />
          <TextField name="minutes-available" label="Minutes available" type="number" min={20} max={120} value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })} />
          <SelectField name="focus" label="Focus" value={form.focus} onChange={(e) => setForm({ ...form, focus: e.target.value })} options={opt(FOCUS, "No focus")} />
          <TextField name="equipment-available" label="Equipment available" hint="Comma separated; empty = full gym" value={form.equipment} onChange={(e) => setForm({ ...form, equipment: e.target.value })} />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.current_pain} onChange={(e) => setForm({ ...form, current_pain: e.target.checked })} />
            I currently have pain or an injury
          </label>
          <div className="sm:col-span-3">
            <Button type="submit" loading={busy} disabled={!isMember && !member}>Recommend a workout</Button>
          </div>
        </form>
      </Card>
      {error && <Alert tone="error">{error}</Alert>}
      {result && (
        <Card title={`${result.goal.replace(/_/g, " ")} · ${result.level}${result.estimated_minutes ? ` · about ${result.estimated_minutes} min` : ""}`}>
          <AiNotice disclaimer={result.disclaimer}>
            <Badge tone={result.personalized ? "green" : "neutral"}>{result.personalized ? "Personalised" : "General"}</Badge>
          </AiNotice>
          <div className="mt-3 space-y-3">
            <BulletList items={result.safety_notes} tone="warn" />
            {result.warm_up && <p className="text-sm"><span className="font-medium">Warm-up:</span> {result.warm_up}</p>}
            <ol className="space-y-2">
              {result.exercises.map((e) => (
                <li key={e.exercise_id} className="rounded-md border border-zinc-200 p-3 text-sm dark:border-zinc-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{e.name}</span>
                    <span className="text-zinc-600 dark:text-zinc-400">
                      {e.duration_minutes ? `${e.duration_minutes} min` : `${e.sets} × ${e.reps}`} · rest {e.rest_seconds}s
                      {e.suggested_load_kg ? ` · ~${e.suggested_load_kg} kg` : ""}
                    </span>
                  </div>
                  {e.substituted_for && <p className="text-xs text-amber-700">Instead of {e.substituted_for}</p>}
                  {e.progression && <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-400">{e.progression}</p>}
                  <BulletList items={e.reasons} tone="muted" />
                  {isMember && e.exercise_type !== "cardio" && (
                    <Button variant="ghost" className="mt-1 px-0" onClick={() => void alternatives(e.exercise_id)}>Show alternatives</Button>
                  )}
                </li>
              ))}
            </ol>
            {result.cool_down && <p className="text-sm"><span className="font-medium">Cool-down:</span> {result.cool_down}</p>}
            <div>
              <p className="text-sm font-medium">Why this recommendation</p>
              <BulletList items={result.reasons} />
              <p className="mt-1 text-xs text-zinc-500">Data used: {result.data_used.join(", ")}.</p>
            </div>
            {result.plan_suggestions.length > 0 && (
              <div>
                <p className="text-sm font-medium">Gym plans that fit</p>
                <ul className="mt-1 space-y-1 text-sm">
                  {result.plan_suggestions.map((p) => (
                    <li key={p.plan_id}>
                      <span className="font-medium">{p.name}</span> ({p.goal.replace(/_/g, " ")}, {p.difficulty}, {p.days_per_week} days/week) — {p.reasons.join(" ")}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </Card>
      )}
      {alts && (
        <Card title={`Alternatives to ${alts.exercise_name}`}>
          {alts.alternatives.length === 0 ? (
            <p className="text-sm text-zinc-500">No suitable alternatives with your equipment and restrictions.</p>
          ) : (
            <ul className="space-y-2 text-sm">
              {alts.alternatives.map((a) => (
                <li key={a.exercise_id}>
                  <span className="font-medium">{a.name}</span> — {a.reasons.join(" ")}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </div>
  );
}
