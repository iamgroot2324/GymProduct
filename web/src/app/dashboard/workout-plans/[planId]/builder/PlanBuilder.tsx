"use client";

import {
  EXERCISE_CATEGORY_LABELS,
  describeError,
  hasPermission,
  isApiError,
  toContentInput,
  type Exercise,
  type PlanContentInput,
  type PlanDayInput,
  type PlanItemInput,
  type WorkoutPlanDetail,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { PlanDetailsFields } from "@/components/plans/PlanDetailsFields";
import { Alert, Badge, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

type ExerciseInfo = { name: string; active: boolean };
const num = "w-20 rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-900";
const text = "w-full rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-900";

function optNumber(value: string): number | null {
  return value.trim() === "" ? null : Number(value);
}

function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length) return list;
  const next = [...list];
  const [entry] = next.splice(from, 1);
  next.splice(to, 0, entry);
  return next;
}

/** Draft editor. Changes are local until "Save draft"; saving sends the revision the editor
 * started from, so a concurrent edit elsewhere is reported instead of overwritten. */
export function PlanBuilder() {
  const { planId } = useParams<{ planId: string }>();
  const router = useRouter();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "workouts:manage");

  const [plan, setPlan] = useState<WorkoutPlanDetail | null>(null);
  const [content, setContent] = useState<PlanContentInput | null>(null);
  const [names, setNames] = useState<Record<string, ExerciseInfo>>({});
  const [dirty, setDirty] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pickerDay, setPickerDay] = useState<number | null>(null);

  function adopt(detail: WorkoutPlanDetail) {
    setPlan(detail);
    setContent(detail.draft ? toContentInput(detail.draft) : null);
    const map: Record<string, ExerciseInfo> = {};
    for (const day of detail.draft?.days ?? []) {
      for (const item of day.items) map[item.exercise.id] = { name: item.exercise.name, active: item.exercise.is_active !== false };
    }
    setNames((current) => ({ ...current, ...map }));
    setDirty(false);
    setConflict(false);
  }

  useEffect(() => {
    if (!gymId || !canManage) return;
    let active = true;
    api.workoutPlans.get(gymId, planId).then(
      (detail) => active && adopt(detail),
      (err: unknown) => active && setLoadError(describeError(err)),
    );
    return () => {
      active = false;
    };
  }, [gymId, planId, canManage]);

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Your role does not allow editing workout plans.</Alert>;
  if (loadError) return <Alert tone="error">{loadError}</Alert>;
  if (!plan) return <FullPageSpinner label="Loading builder…" />;
  if (!plan.can_edit) return <Alert tone="warning">You can view this plan but not edit it (trainers edit their own plans).</Alert>;
  if (plan.status === "archived") return <Alert tone="warning">Archived plans cannot be edited. Restore the plan first.</Alert>;
  if (!content) {
    return (
      <Alert tone="info">
        This plan has no draft. <Link href={`/dashboard/workout-plans/${plan.id}`} className="underline">Start a new version</Link> to edit it.
      </Alert>
    );
  }
  const current = content;

  function update(next: PlanContentInput) {
    setContent(next);
    setDirty(true);
    setNotice(null);
  }
  const setDays = (days: PlanDayInput[]) => update({ ...current, days });
  const setDay = (index: number, patch: Partial<PlanDayInput>) =>
    setDays(current.days.map((d, i) => (i === index ? { ...d, ...patch } : d)));
  const setItem = (dayIndex: number, itemIndex: number, patch: Partial<PlanItemInput>) =>
    setDay(dayIndex, { items: (current.days[dayIndex].items ?? []).map((it, i) => (i === itemIndex ? { ...it, ...patch } : it)) });

  function moveItemToDay(dayIndex: number, itemIndex: number, target: number) {
    const days = current.days.map((d) => ({ ...d, items: [...(d.items ?? [])] }));
    const [entry] = days[dayIndex].items.splice(itemIndex, 1);
    days[target].items.push(entry);
    setDays(days);
  }

  function addExercise(dayIndex: number, exercise: Exercise) {
    setNames((n) => ({ ...n, [exercise.id]: { name: exercise.name, active: exercise.is_active } }));
    const reps = exercise.default_reps?.split("-").map(Number);
    const item: PlanItemInput = {
      exercise_id: exercise.id,
      sets: exercise.default_sets ?? 3,
      reps_min: reps?.[0] ?? (exercise.default_duration_seconds ? null : 10),
      reps_max: reps?.[1] ?? null,
      rest_seconds: exercise.default_rest_seconds ?? 60,
      duration_seconds: exercise.default_duration_seconds ?? null,
      load_kg: null,
      notes: null,
    };
    setDay(dayIndex, { items: [...(current.days[dayIndex].items ?? []), item] });
    setPickerDay(null);
  }

  async function save(): Promise<WorkoutPlanDetail | null> {
    if (!plan) return null;
    setBusy(true);
    setError(null);
    try {
      const saved = await api.workoutPlans.saveDraft(gymId, plan.id, plan.revision, current);
      adopt(saved);
      setNotice("Draft saved.");
      return saved;
    } catch (err) {
      if (isApiError(err) && err.code === "plan_revision_conflict") setConflict(true);
      setError(describeError(err));
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    const latest = dirty ? await save() : plan;
    if (!latest) return;
    if (latest.publish_issues.length > 0) {
      setError(`Not ready to publish: ${latest.publish_issues.join(" ")}`);
      return;
    }
    setBusy(true);
    try {
      await api.workoutPlans.publish(gymId, latest.id, latest.revision);
      router.push(`/dashboard/workout-plans/${latest.id}`);
    } catch (err) {
      setError(describeError(err));
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link href={`/dashboard/workout-plans/${plan.id}`} className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Plan</Link>
          <h1 className="mt-1 text-2xl font-bold tracking-tight">Plan builder</h1>
          <p className="text-sm text-zinc-500">
            {plan.current_version > 0 ? `Draft of version ${plan.current_version + 1}. Version ${plan.current_version} stays unchanged until you publish.` : "Draft — not visible to members until published."}
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" loading={busy} disabled={!dirty} onClick={() => void save()}>Save draft</Button>
          <Button loading={busy} onClick={() => void publish()}>Publish</Button>
        </div>
      </div>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
      {conflict && (
        <Alert tone="warning">
          Someone else changed this plan. <button type="button" className="underline" onClick={() => {
            void api.workoutPlans.get(gymId, plan.id).then(adopt, (err: unknown) => setError(describeError(err)));
          }}>Reload the latest draft</button> (your unsaved changes will be lost).
        </Alert>
      )}

      <Card title="Plan details">
        <PlanDetailsFields value={current} onChange={(details) => update({ ...current, ...details })} />
      </Card>

      {current.days.map((day, dayIndex) => (
        <Card key={day.key ?? `new-${dayIndex}`}
          title={`Day ${dayIndex + 1}${day.is_rest_day ? " · rest / recovery" : ""}`}
          actions={
            <div className="flex gap-1">
              <Button variant="ghost" aria-label="Move day up" disabled={dayIndex === 0} onClick={() => setDays(move(current.days, dayIndex, dayIndex - 1))}>↑</Button>
              <Button variant="ghost" aria-label="Move day down" disabled={dayIndex === current.days.length - 1} onClick={() => setDays(move(current.days, dayIndex, dayIndex + 1))}>↓</Button>
              <Button variant="ghost" onClick={() => setDays(current.days.filter((_, i) => i !== dayIndex))}>Remove day</Button>
            </div>
          }>
          <div className="grid gap-3 sm:grid-cols-[2fr_3fr_auto] sm:items-end">
            <label className="text-sm">
              <span className="mb-1 block font-medium">Day name</span>
              <input className={text} value={day.title} maxLength={120} onChange={(e) => setDay(dayIndex, { title: e.target.value })} />
            </label>
            <label className="text-sm">
              <span className="mb-1 block font-medium">Description / instructions</span>
              <input className={text} value={day.notes ?? ""} maxLength={1000} onChange={(e) => setDay(dayIndex, { notes: e.target.value || null })} />
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={Boolean(day.is_rest_day)} disabled={(day.items ?? []).length > 0}
                onChange={(e) => setDay(dayIndex, { is_rest_day: e.target.checked })} />
              Rest day
            </label>
          </div>

          {!day.is_rest_day && (
            <div className="mt-4 space-y-2">
              {(day.items ?? []).length === 0 && <p className="text-sm text-zinc-500">No exercises yet.</p>}
              {(day.items ?? []).map((item, itemIndex) => {
                const info = names[item.exercise_id];
                return (
                  <div key={item.key ?? `${item.exercise_id}-${itemIndex}`} className="rounded-md border border-zinc-200 p-3 dark:border-zinc-700">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-medium">
                        {itemIndex + 1}. {info?.name ?? "Exercise"}
                        {info && !info.active && <span className="ml-2"><Badge tone="amber">Archived</Badge></span>}
                      </p>
                      <div className="flex flex-wrap gap-1">
                        <Button variant="ghost" aria-label="Move exercise up" disabled={itemIndex === 0}
                          onClick={() => setDay(dayIndex, { items: move(day.items ?? [], itemIndex, itemIndex - 1) })}>↑</Button>
                        <Button variant="ghost" aria-label="Move exercise down" disabled={itemIndex === (day.items ?? []).length - 1}
                          onClick={() => setDay(dayIndex, { items: move(day.items ?? [], itemIndex, itemIndex + 1) })}>↓</Button>
                        <select aria-label="Move to day" className={num + " w-auto"} value=""
                          onChange={(e) => e.target.value && moveItemToDay(dayIndex, itemIndex, Number(e.target.value))}>
                          <option value="">Move to…</option>
                          {current.days.map((d, i) => (i !== dayIndex && !d.is_rest_day ? <option key={i} value={i}>Day {i + 1}</option> : null))}
                        </select>
                        <Button variant="ghost" onClick={() => setDay(dayIndex, { items: (day.items ?? []).filter((_, i) => i !== itemIndex) })}>Remove</Button>
                      </div>
                    </div>
                    <div className="mt-2 flex flex-wrap items-end gap-3 text-xs">
                      <label>Sets<input type="number" min={1} max={20} className={num + " block"} value={item.sets}
                        onChange={(e) => setItem(dayIndex, itemIndex, { sets: Number(e.target.value) })} /></label>
                      <label>Reps min<input type="number" min={1} max={500} className={num + " block"} value={item.reps_min ?? ""}
                        onChange={(e) => setItem(dayIndex, itemIndex, { reps_min: optNumber(e.target.value) })} /></label>
                      <label>Reps max<input type="number" min={1} max={500} className={num + " block"} value={item.reps_max ?? ""}
                        onChange={(e) => setItem(dayIndex, itemIndex, { reps_max: optNumber(e.target.value) })} /></label>
                      <label>Load (kg)<input type="number" min={0} max={1000} step="0.5" className={num + " block"} value={item.load_kg ?? ""}
                        onChange={(e) => setItem(dayIndex, itemIndex, { load_kg: e.target.value.trim() || null })} /></label>
                      <label>Rest (s)<input type="number" min={0} max={900} className={num + " block"} value={item.rest_seconds ?? 60}
                        onChange={(e) => setItem(dayIndex, itemIndex, { rest_seconds: Number(e.target.value) })} /></label>
                      <label>Duration (s)<input type="number" min={1} max={14400} className={num + " block"} value={item.duration_seconds ?? ""}
                        onChange={(e) => setItem(dayIndex, itemIndex, { duration_seconds: optNumber(e.target.value) })} /></label>
                      <label className="min-w-48 flex-1">Instructions<input className={text + " block"} maxLength={500} value={item.notes ?? ""}
                        onChange={(e) => setItem(dayIndex, itemIndex, { notes: e.target.value || null })} /></label>
                    </div>
                  </div>
                );
              })}
              {pickerDay === dayIndex ? (
                <ExercisePicker gymId={gymId} onPick={(exercise) => addExercise(dayIndex, exercise)} onClose={() => setPickerDay(null)} />
              ) : (
                <Button variant="secondary" disabled={(day.items ?? []).length >= 50} onClick={() => setPickerDay(dayIndex)}>Add exercise</Button>
              )}
            </div>
          )}
        </Card>
      ))}
      <div className="flex gap-2">
        <Button variant="secondary" disabled={current.days.length >= 7}
          onClick={() => setDays([...current.days, { title: `Workout ${String.fromCharCode(65 + current.days.filter((d) => !d.is_rest_day).length)}`, items: [] }])}>Add workout day</Button>
        <Button variant="secondary" disabled={current.days.length >= 7}
          onClick={() => setDays([...current.days, { title: "Rest", is_rest_day: true, items: [] }])}>Add rest day</Button>
      </div>
    </div>
  );
}

/** Search the library (active exercises only) and pick one. */
function ExercisePicker({ gymId, onPick, onClose }: { gymId: string; onPick: (e: Exercise) => void; onClose: () => void }) {
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<Exercise[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const timer = setTimeout(() => {
      api.exercises.list(gymId, { q: search.trim() || undefined, limit: 12, sort: "name" }).then(
        (page) => active && setResults(page.items),
        (err: unknown) => active && setError(describeError(err)),
      );
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [gymId, search]);

  return (
    <div className="rounded-md border border-emerald-300 p-3 dark:border-emerald-800">
      <div className="flex gap-2">
        <input type="search" autoFocus value={search} onChange={(e) => setSearch(e.target.value)}
          placeholder="Search exercises by name or muscle…" aria-label="Search exercises" className={text} />
        <Button variant="ghost" onClick={onClose}>Close</Button>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {results === null ? (
        <p className="mt-2 text-sm text-zinc-500">Searching…</p>
      ) : results.length === 0 ? (
        <p className="mt-2 text-sm text-zinc-500">No exercises found.</p>
      ) : (
        <ul className="mt-2 divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {results.map((e) => (
            <li key={e.id} className="flex items-center justify-between py-1.5">
              <span>{e.name} <span className="text-xs text-zinc-500">{EXERCISE_CATEGORY_LABELS[e.category]}{e.source === "gym" ? " · gym" : ""}</span></span>
              <Button variant="secondary" onClick={() => onPick(e)}>Add</Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
