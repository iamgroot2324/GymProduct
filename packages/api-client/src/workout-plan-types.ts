/**
 * Milestone 5 contract: workout plan builder (mirrors backend/app/schemas/workout_plan.py).
 * Draft edits must send the plan `revision` they started from; a stale revision returns 409
 * `plan_revision_conflict`. Loads are decimal strings in kilograms (e.g. "60.50").
 */
import type { Difficulty, ExerciseCategory } from "./exercise-types";
import type { PageParams } from "./types";

export type WorkoutGoal =
  | "muscle_building"
  | "weight_management"
  | "strength"
  | "endurance"
  | "general_fitness"
  | "rehabilitation_support";
export type PlanStatus = "draft" | "published" | "archived";

export interface PlanItemInput {
  key?: string | null;
  exercise_id: string;
  sets: number;
  reps_min?: number | null;
  reps_max?: number | null;
  load_kg?: string | null;
  rest_seconds?: number;
  duration_seconds?: number | null;
  notes?: string | null;
}

export interface PlanDayInput {
  key?: string | null;
  title: string;
  notes?: string | null;
  is_rest_day?: boolean;
  items?: PlanItemInput[];
}

export interface PlanDetailsInput {
  name: string;
  description?: string | null;
  goal: WorkoutGoal;
  difficulty: Difficulty;
  duration_weeks: number;
  days_per_week: number;
  trainer_notes?: string | null;
}

export interface PlanContentInput extends PlanDetailsInput {
  days: PlanDayInput[];
}

export interface ExerciseRef {
  id: string;
  name: string;
  category: ExerciseCategory | null;
  source: "system" | "gym" | null;
  is_active: boolean | null;
}

export interface PlanItem {
  key: string;
  position: number;
  exercise: ExerciseRef;
  sets: number;
  reps_min: number | null;
  reps_max: number | null;
  load_kg: string | null;
  rest_seconds: number;
  duration_seconds: number | null;
  notes: string | null;
}

export interface PlanDay {
  key: string;
  day_number: number;
  title: string;
  notes: string | null;
  is_rest_day: boolean;
  items: PlanItem[];
}

export interface PlanContent {
  name: string;
  description: string | null;
  goal: WorkoutGoal;
  difficulty: Difficulty;
  duration_weeks: number;
  days_per_week: number;
  trainer_notes: string | null;
  days: PlanDay[];
  disclaimer: string | null;
}

export interface WorkoutPlan {
  id: string;
  name: string;
  goal: WorkoutGoal;
  difficulty: Difficulty;
  status: PlanStatus;
  current_version: number;
  has_draft: boolean;
  revision: number;
  owner_trainer: { id: string; full_name: string } | null;
  can_edit: boolean;
  published_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlanVersionSummary {
  version: number;
  name: string;
  goal: WorkoutGoal;
  difficulty: Difficulty;
  created_at: string;
  created_by_name: string | null;
}

export interface PlanVersion extends PlanVersionSummary {
  content: PlanContent;
}

export interface WorkoutPlanDetail extends WorkoutPlan {
  draft: PlanContent | null;
  published: PlanVersion | null;
  publish_issues: string[];
}

export interface WorkoutPlanListParams extends PageParams {
  q?: string;
  status?: PlanStatus;
  goal?: WorkoutGoal;
  difficulty?: Difficulty;
  owner_trainer_id?: string;
  include_archived?: boolean;
  sort?: "name" | "-name" | "-updated_at" | "-created_at";
}

export const WORKOUT_GOAL_LABELS: Record<WorkoutGoal, string> = {
  muscle_building: "Muscle building",
  weight_management: "Weight management",
  strength: "Strength",
  endurance: "Endurance",
  general_fitness: "General fitness",
  rehabilitation_support: "Rehabilitation-oriented exercise",
};

export const PLAN_STATUS_LABELS: Record<PlanStatus, string> = {
  draft: "Draft",
  published: "Published",
  archived: "Archived",
};

/** "3 × 8-12 · 60 kg · 90 s rest" style prescription summary. */
export function prescription(item: Pick<PlanItem, "sets" | "reps_min" | "reps_max" | "load_kg" | "duration_seconds" | "rest_seconds">): string {
  const reps = item.reps_min ? (item.reps_max && item.reps_max !== item.reps_min ? `${item.reps_min}-${item.reps_max}` : `${item.reps_min}`) : null;
  const parts = [`${item.sets} × ${reps ?? `${item.duration_seconds ?? 0} s`}`];
  if (reps && item.duration_seconds) parts.push(`${item.duration_seconds} s`);
  if (item.load_kg && Number(item.load_kg) > 0) parts.push(`${Number(item.load_kg)} kg`);
  parts.push(`${item.rest_seconds} s rest`);
  return parts.join(" · ");
}

/** Convert a returned plan (draft or version) back into editable input. */
export function toContentInput(content: PlanContent): PlanContentInput {
  return {
    name: content.name,
    description: content.description,
    goal: content.goal,
    difficulty: content.difficulty,
    duration_weeks: content.duration_weeks,
    days_per_week: content.days_per_week,
    trainer_notes: content.trainer_notes,
    days: content.days.map((day) => ({
      key: day.key,
      title: day.title,
      notes: day.notes,
      is_rest_day: day.is_rest_day,
      items: day.items.map((item) => ({
        key: item.key,
        exercise_id: item.exercise.id,
        sets: item.sets,
        reps_min: item.reps_min,
        reps_max: item.reps_max,
        load_kg: item.load_kg,
        rest_seconds: item.rest_seconds,
        duration_seconds: item.duration_seconds,
        notes: item.notes,
      })),
    })),
  };
}
