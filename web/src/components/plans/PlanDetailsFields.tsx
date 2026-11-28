"use client";

import {
  DIFFICULTY_LABELS,
  WORKOUT_GOAL_LABELS,
  type Difficulty,
  type PlanDetailsInput,
  type WorkoutGoal,
} from "@gymnexus/api-client";

import { Alert, SelectField, TextAreaField, TextField } from "@/components/ui";

const options = <T extends string>(labels: Record<T, string>) =>
  (Object.entries(labels) as [T, string][]).map(([value, label]) => ({ value, label }));

export const REHAB_NOTE =
  "Rehabilitation-oriented plans are exercise programming only. They are not medical treatment and must not be used to diagnose injuries or conditions.";

/** Plan name, goal, difficulty, schedule and notes (controlled). */
export function PlanDetailsFields({ value, onChange, errors = {} }: {
  value: PlanDetailsInput;
  onChange: (next: PlanDetailsInput) => void;
  errors?: Record<string, string>;
}) {
  const set = (patch: Partial<PlanDetailsInput>) => onChange({ ...value, ...patch });
  return (
    <div className="space-y-4">
      <TextField label="Plan name" name="name" required maxLength={120} value={value.name}
        onChange={(e) => set({ name: e.target.value })} error={errors.name} />
      <div className="grid gap-4 sm:grid-cols-4">
        <SelectField label="Goal" name="goal" value={value.goal} options={options(WORKOUT_GOAL_LABELS)}
          onChange={(e) => set({ goal: e.target.value as WorkoutGoal })} error={errors.goal} />
        <SelectField label="Difficulty" name="difficulty" value={value.difficulty} options={options(DIFFICULTY_LABELS)}
          onChange={(e) => set({ difficulty: e.target.value as Difficulty })} error={errors.difficulty} />
        <TextField label="Duration (weeks)" name="duration_weeks" type="number" min={1} max={52}
          value={String(value.duration_weeks)} onChange={(e) => set({ duration_weeks: Number(e.target.value) })}
          error={errors.duration_weeks} />
        <TextField label="Training days / week" name="days_per_week" type="number" min={1} max={7}
          value={String(value.days_per_week)} onChange={(e) => set({ days_per_week: Number(e.target.value) })}
          error={errors.days_per_week} />
      </div>
      {value.goal === "rehabilitation_support" && <Alert tone="warning">{REHAB_NOTE}</Alert>}
      <TextAreaField label="Description" name="description" rows={2} maxLength={5000} value={value.description ?? ""}
        onChange={(e) => set({ description: e.target.value || null })} error={errors.description} />
      <TextAreaField label="Trainer notes" name="trainer_notes" rows={2} maxLength={5000} value={value.trainer_notes ?? ""}
        onChange={(e) => set({ trainer_notes: e.target.value || null })} error={errors.trainer_notes} />
    </div>
  );
}
