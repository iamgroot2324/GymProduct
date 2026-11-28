/**
 * Milestone 5 contract: member workout assignments (mirrors
 * backend/app/schemas/workout_assignment.py). An assignment always points at the exact
 * published plan version it was created with.
 */
import type { PageParams } from "./types";
import type { PlanVersion } from "./workout-plan-types";

export type AssignmentKind = "personal" | "general";
export type AssignmentStatus = "active" | "paused" | "ended";

export interface AssignmentCreate {
  member_id: string;
  plan_id: string;
  version?: number | null;
  kind?: AssignmentKind;
  trainer_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  instructions?: string | null;
}

export interface WorkoutAssignment {
  id: string;
  member: { id: string; member_code: string; full_name: string };
  plan: {
    id: string;
    name: string;
    version: number;
    version_name: string;
    latest_version: number;
    newer_version_available: boolean;
  };
  trainer: { id: string; full_name: string } | null;
  kind: AssignmentKind;
  status: AssignmentStatus;
  status_reason: string | null;
  start_date: string;
  end_date: string;
  instructions: string | null;
  can_manage: boolean;
  created_at: string;
  updated_at: string;
}

export interface AssignmentEvent {
  id: string;
  action: "assigned" | "paused" | "resumed" | "ended" | string;
  reason: string | null;
  actor_name: string | null;
  occurred_at: string;
  details: Record<string, unknown>;
}

export interface WorkoutAssignmentDetail extends WorkoutAssignment {
  history: AssignmentEvent[];
  plan_version: PlanVersion;
}

export interface AssignmentListParams extends PageParams {
  member_id?: string;
  trainer_id?: string;
  plan_id?: string;
  status?: AssignmentStatus | "open";
}

/** A member's own assignment (member app). */
export interface MyAssignment {
  id: string;
  plan_name: string;
  version: number;
  trainer_name: string | null;
  kind: AssignmentKind;
  status: AssignmentStatus;
  start_date: string;
  end_date: string;
  instructions: string | null;
  assigned_at: string;
}

export interface MyAssignmentDetail extends MyAssignment {
  plan_version: PlanVersion;
}

export const ASSIGNMENT_STATUS_LABELS: Record<AssignmentStatus, string> = {
  active: "Active",
  paused: "Paused",
  ended: "Ended",
};

export const ASSIGNMENT_KIND_LABELS: Record<AssignmentKind, string> = {
  personal: "Personal training",
  general: "General programme",
};
