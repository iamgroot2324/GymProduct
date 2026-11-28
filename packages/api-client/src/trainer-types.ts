/**
 * Milestone 5 contract: trainer management (mirrors backend/app/schemas/trainer.py).
 *
 * Availability times are gym-local wall-clock "HH:MM[:SS]" strings (see `timezone`);
 * time-off and session timestamps are UTC ISO strings.
 */
import type { PageParams } from "./types";

export type EmploymentStatus = "active" | "suspended" | "inactive";

export interface Qualification {
  name: string;
  issuer?: string | null;
  year?: number | null;
  expires_on?: string | null;
  kind?: "qualification" | "certification";
}

export interface TrainerAccount {
  state: "linked" | "invited" | "not_linked";
  membership_status: string | null;
  invitation_status: string | null;
  invitation_expires_at: string | null;
}

export interface Trainer {
  id: string;
  full_name: string;
  email: string;
  phone: string | null;
  specializations: string[];
  qualifications: Qualification[];
  experience_years: number | null;
  bio: string | null;
  employment_status: EmploymentStatus;
  joining_date: string | null;
  has_photo: boolean;
  account: TrainerAccount;
  active_members: number;
  created_at: string;
  updated_at: string;
}

export interface TrainerCreate {
  full_name: string;
  email: string;
  phone?: string | null;
  specializations?: string[];
  qualifications?: Qualification[];
  experience_years?: number | null;
  bio?: string | null;
  joining_date?: string | null;
}

export type TrainerUpdate = Partial<TrainerCreate>;

export interface TrainerListParams extends PageParams {
  q?: string;
  status?: EmploymentStatus;
  specialization?: string;
  sort?: "name" | "-name" | "joining_date" | "-joining_date" | "created_at" | "-created_at";
}

export interface TrainerInvite {
  invite_url: string;
  email: string;
  email_delivery: "queued" | "disabled";
  expires_at: string;
}

export interface TrainerStatusEvent {
  id: string;
  from_status: EmploymentStatus | null;
  to_status: EmploymentStatus;
  reason: string | null;
  actor_name: string | null;
  occurred_at: string;
}

export interface AvailabilitySlot {
  weekday: number; // ISO: 1 = Monday ... 7 = Sunday
  start_time: string;
  end_time: string;
}

export interface Availability {
  timezone: string;
  slots: AvailabilitySlot[];
}

export interface TimeOff {
  id: string;
  starts_at: string;
  ends_at: string;
  reason: string | null;
  created_at: string;
}

export interface TimeOffCreate {
  starts_at: string;
  ends_at: string;
  reason?: string | null;
}

export interface LinkedMember {
  id: string;
  member_code: string;
  full_name: string;
  status: string;
  has_photo: boolean;
}

export interface TrainerMemberLink {
  id: string;
  trainer_id: string;
  trainer_name: string;
  member: LinkedMember;
  status: "active" | "ended";
  started_at: string;
  ended_at: string | null;
  end_reason: string | null;
}

export interface TrainerStats {
  employment_status: EmploymentStatus;
  active_members: number;
  upcoming_sessions: number;
  sessions_next_7_days: number;
  booked_hours_next_7_days: number;
  completed_sessions_30_days: number;
  no_show_sessions_30_days: number;
  cancelled_sessions_30_days: number;
  completed_sessions_total: number;
  active_workout_assignments: number;
  weekly_available_hours: number;
}

export interface UpcomingSession {
  id: string;
  starts_at: string;
  ends_at: string;
  member_id: string;
  member_name: string;
}

export interface TrainerDashboard {
  trainer: Trainer;
  stats: TrainerStats;
  next_sessions: UpcomingSession[];
}

export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const;

export const EMPLOYMENT_STATUS_LABELS: Record<EmploymentStatus, string> = {
  active: "Active",
  suspended: "Suspended",
  inactive: "Inactive",
};
