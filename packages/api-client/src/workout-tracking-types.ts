/**
 * Milestone 5 contract: workout tracking (mirrors backend/app/schemas/workout_tracking.py).
 * `planned` is the immutable prescription from the assigned plan version; `sets` are what the
 * member actually did. Weights are decimal strings in kilograms.
 */
import type { PageParams } from "./types";

export type WorkoutStatus = "in_progress" | "completed" | "abandoned";
export type ExerciseLogStatus = "completed" | "skipped";

export interface SetRecordInput {
  reps?: number | null;
  weight_kg?: string | null;
  duration_seconds?: number | null;
}

export interface WorkoutSet {
  set_number: number;
  reps: number | null;
  weight_kg: string | null;
  duration_seconds: number | null;
  recorded_at: string;
}

export interface WorkoutExercise {
  id: string;
  position: number;
  exercise: { id: string; name: string };
  planned: {
    sets: number;
    reps_min: number | null;
    reps_max: number | null;
    load_kg: string | null;
    rest_seconds: number;
    duration_seconds: number | null;
    notes: string | null;
  };
  status: ExerciseLogStatus | null;
  skip_reason: string | null;
  completed_at: string | null;
  sets: WorkoutSet[];
}

export interface WorkoutTotals {
  exercises_total: number;
  exercises_completed: number;
  exercises_skipped: number;
  sets_recorded: number;
  total_volume_kg: string;
}

export interface WorkoutSummary {
  id: string;
  status: WorkoutStatus;
  workout_date: string;
  assignment_id: string;
  plan_name: string;
  plan_version: number;
  day_number: number;
  day_title: string;
  started_at: string;
  completed_at: string | null;
  totals: WorkoutTotals;
}

export interface WorkoutSession extends WorkoutSummary {
  day_notes: string | null;
  notes: string | null;
  exercises: WorkoutExercise[];
}

export interface PersonalRecord {
  exercise: { id: string; name: string };
  heaviest_kg: string | null;
  heaviest_reps: number | null;
  heaviest_on: string | null;
  most_reps: number | null;
  most_reps_on: string | null;
  longest_seconds: number | null;
  longest_on: string | null;
}

export interface WorkoutProgress {
  completed_total: number;
  completed_last_7_days: number;
  completed_last_30_days: number;
  abandoned_last_30_days: number;
  weekly: { week_start: string; completed: number }[];
  weekly_target: number | null;
  current_week_completed: number;
  personal_records: PersonalRecord[];
}

export interface ExerciseHistoryPoint {
  workout_id: string;
  workout_date: string;
  sets: number;
  best_weight_kg: string | null;
  best_reps: number | null;
  volume_kg: string;
  longest_seconds: number | null;
}

export interface WorkoutHistoryParams extends PageParams {
  status?: WorkoutStatus;
}

export const WORKOUT_STATUS_LABELS: Record<WorkoutStatus, string> = {
  in_progress: "In progress",
  completed: "Completed",
  abandoned: "Abandoned",
};

/** "3 × 8-12 · 60 kg" style planned prescription. */
export function plannedSummary(p: WorkoutExercise["planned"]): string {
  const reps = p.reps_min ? (p.reps_max && p.reps_max !== p.reps_min ? `${p.reps_min}-${p.reps_max}` : `${p.reps_min}`) : null;
  const parts = [`${p.sets} × ${reps ?? `${p.duration_seconds ?? 0} s`}`];
  if (p.load_kg && Number(p.load_kg) > 0) parts.push(`${Number(p.load_kg)} kg`);
  parts.push(`${p.rest_seconds} s rest`);
  return parts.join(" · ");
}

/** "8 reps × 45.5 kg" style actual set. */
export function setSummary(s: WorkoutSet): string {
  const parts: string[] = [];
  if (s.reps != null) parts.push(`${s.reps} reps`);
  if (s.weight_kg != null && Number(s.weight_kg) > 0) parts.push(`${Number(s.weight_kg)} kg`);
  if (s.duration_seconds != null) parts.push(`${s.duration_seconds} s`);
  return parts.join(" × ");
}
