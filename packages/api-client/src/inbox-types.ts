/** Personal notification inbox (Milestone 5; mirrors backend/app/api/v1/routes/inbox.py). */

export interface InboxNotification {
  id: string;
  kind: string;
  subject: string;
  body: string;
  related_type: string | null;
  related_id: string | null;
  created_at: string;
  read_at: string | null;
}

export interface EmailConsent {
  email_reminders: boolean;
  has_email: boolean;
}

/** Web dashboard path for a notification (member logins see their self-service pages). */
export function notificationWebLink(n: InboxNotification, isMember: boolean): string | null {
  switch (n.related_type) {
    case "training_session":
      return isMember ? "/dashboard/my-sessions" : `/dashboard/training-sessions/${n.related_id}`;
    case "workout_assignment":
      return isMember ? "/dashboard/my-workouts" : `/dashboard/workout-assignments/${n.related_id}`;
    case "workout_plan":
      return isMember ? null : `/dashboard/workout-plans/${n.related_id}`;
    default:
      return null;
  }
}
