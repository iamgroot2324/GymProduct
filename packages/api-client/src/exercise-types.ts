/**
 * Milestone 5 contract: exercise library (mirrors backend/app/schemas/exercise.py).
 * System exercises are shared by all gyms and read-only; gym exercises belong to one gym.
 */
import type { PageParams } from "./types";

export type ExerciseCategory = "chest" | "back" | "shoulders" | "arms" | "legs" | "core" | "cardio" | "full_body";
export type ExerciseType = "strength" | "cardio" | "mobility" | "plyometric" | "stretching" | "balance";
export type Difficulty = "beginner" | "intermediate" | "advanced";

export interface Exercise {
  id: string;
  source: "system" | "gym";
  name: string;
  description: string | null;
  category: ExerciseCategory;
  target_muscles: string[];
  equipment: string[];
  exercise_type: ExerciseType;
  difficulty: Difficulty;
  instructions: string[];
  default_sets: number | null;
  default_reps: string | null;
  default_rest_seconds: number | null;
  default_duration_seconds: number | null;
  media_url: string | null;
  is_active: boolean;
  editable: boolean;
  created_at: string;
  updated_at: string;
}

export interface ExerciseCreate {
  name: string;
  category: ExerciseCategory;
  exercise_type: ExerciseType;
  difficulty: Difficulty;
  description?: string | null;
  target_muscles?: string[] | null;
  equipment?: string[] | null;
  instructions?: string[] | null;
  default_sets?: number | null;
  default_reps?: string | null;
  default_rest_seconds?: number | null;
  default_duration_seconds?: number | null;
  media_url?: string | null;
}

export type ExerciseUpdate = Partial<ExerciseCreate>;

export interface ExerciseFilters {
  q?: string;
  category?: ExerciseCategory;
  equipment?: string;
  difficulty?: Difficulty;
  exercise_type?: ExerciseType;
  source?: "all" | "system" | "gym";
  include_archived?: boolean;
}

export interface ExerciseListParams extends ExerciseFilters, PageParams {
  sort?: "name" | "-name" | "category" | "difficulty" | "-difficulty" | "-created_at";
}

export interface ExerciseFacets {
  categories: { category: ExerciseCategory; count: number }[];
  equipment: string[];
}

export const EXERCISE_CATEGORY_LABELS: Record<ExerciseCategory, string> = {
  chest: "Chest",
  back: "Back",
  shoulders: "Shoulders",
  arms: "Arms",
  legs: "Legs",
  core: "Core",
  cardio: "Cardio",
  full_body: "Full body",
};

export const EXERCISE_TYPE_LABELS: Record<ExerciseType, string> = {
  strength: "Strength",
  cardio: "Cardio",
  mobility: "Mobility",
  plyometric: "Plyometric",
  stretching: "Stretching",
  balance: "Balance",
};

export const DIFFICULTY_LABELS: Record<Difficulty, string> = {
  beginner: "Beginner",
  intermediate: "Intermediate",
  advanced: "Advanced",
};

/** "8-12 reps · 3 sets · 90 s rest" style summary of an exercise's recommendation. */
export function exerciseRecommendation(e: Pick<Exercise, "default_sets" | "default_reps" | "default_rest_seconds" | "default_duration_seconds">): string {
  const parts: string[] = [];
  if (e.default_sets) parts.push(`${e.default_sets} set${e.default_sets === 1 ? "" : "s"}`);
  if (e.default_reps) parts.push(`${e.default_reps} reps`);
  if (e.default_duration_seconds) {
    const s = e.default_duration_seconds;
    parts.push(s >= 60 ? `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}` : `${s} s`);
  }
  if (e.default_rest_seconds != null) parts.push(`${e.default_rest_seconds} s rest`);
  return parts.join(" · ") || "No recommendation";
}

/** Client-side mirror of the server's media URL rule (the server re-checks). */
export function isSafeMediaUrl(value: string): boolean {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    return (
      url.protocol === "https:" &&
      !url.username &&
      !url.password &&
      host.includes(".") &&
      !/^[\d.]+$/.test(host) &&
      !host.startsWith("[") &&
      !/(^|\.)(localhost|local|internal)$/.test(host) &&
      !/\s/.test(value) &&
      value.length <= 500
    );
  } catch {
    return false;
  }
}
