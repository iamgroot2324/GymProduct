/**
 * Milestone 5 contract: personal-training sessions (mirrors
 * backend/app/schemas/training_session.py). Send times as ISO strings WITH an offset; display
 * them in the gym's time zone (`timezone` / `gym.timezone`).
 */
import type { PageParams } from "./types";

export type SessionStatus = "scheduled" | "completed" | "cancelled" | "no_show";
export type BookingState = "pending_confirmation" | "confirmed" | "completed" | "cancelled" | "no_show";

export interface TrainingSession {
  id: string;
  trainer: { id: string; full_name: string };
  member: { id: string; full_name: string; member_code: string };
  starts_at: string;
  ends_at: string;
  duration_minutes: number;
  status: SessionStatus;
  booking_state: BookingState;
  confirmed_at: string | null;
  outside_availability: boolean;
  override_reason: string | null;
  cancel_reason: string | null;
  cancelled_at: string | null;
  completed_at: string | null;
  notes: string | null;
  can_manage: boolean;
  created_at: string;
}

export interface SessionEvent {
  id: string;
  action: string;
  reason: string | null;
  actor_name: string | null;
  occurred_at: string;
  details: Record<string, unknown>;
}

export interface TrainingSessionDetail extends TrainingSession {
  history: SessionEvent[];
  timezone: string;
}

export interface SessionBookInput {
  trainer_id: string;
  member_id: string;
  starts_at: string;
  duration_minutes?: number;
  notes?: string | null;
  override_reason?: string | null;
}

export interface SessionRescheduleInput {
  starts_at: string;
  duration_minutes?: number;
  reason?: string | null;
  override_reason?: string | null;
}

export interface SessionListParams extends PageParams {
  trainer_id?: string;
  member_id?: string;
  status?: SessionStatus;
  when?: "upcoming" | "past" | "all";
  date_from?: string;
  date_to?: string;
}

export interface MySession {
  id: string;
  trainer_id: string;
  trainer_name: string;
  starts_at: string;
  ends_at: string;
  duration_minutes: number;
  status: SessionStatus;
  booking_state: BookingState;
  cancel_reason: string | null;
  notes: string | null;
  can_change: boolean;
}

export interface AvailableSlots {
  trainer_id: string;
  timezone: string;
  duration_minutes: number;
  slots: { starts_at: string; ends_at: string }[];
}

export interface SlotParams {
  trainer_id: string;
  date_from?: string;
  date_to?: string;
  duration_minutes?: number;
  step_minutes?: 15 | 30 | 60;
}

export interface BookableTrainer {
  id: string;
  full_name: string;
  specializations: string[];
  has_photo: boolean;
}

export const BOOKING_STATE_LABELS: Record<BookingState, string> = {
  pending_confirmation: "Awaiting confirmation",
  confirmed: "Confirmed",
  completed: "Completed",
  cancelled: "Cancelled",
  no_show: "No-show",
};
