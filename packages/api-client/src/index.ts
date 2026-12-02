export * from "./ai-types";
export * from "./attendance-types";
export * from "./client";
export * from "./errors";
export * from "./exercise-types";
export * from "./finance-types";
export * from "./inbox-types";
export * from "./membership-types";
export * from "./trainer-types";
export * from "./training-session-types";
export * from "./types";
export * from "./validation";
export * from "./workout-assignment-types";
export * from "./workout-plan-types";
export * from "./workout-tracking-types";

import type { GymRole, Membership, Permission, StaffAssignableRole } from "./types";

/** UI helper: does this membership grant `permission`? (The server always re-checks.) */
export function hasPermission(membership: Membership | null | undefined, permission: Permission) {
  return Boolean(membership && membership.status === "active" && membership.permissions.includes(permission));
}

/**
 * Roles an actor may invite, assign, change or remove — mirrors backend/app/core/rbac.py.
 * Used to tailor the UI; the API enforces the same hierarchy.
 */
export const MANAGEABLE_ROLES: Record<GymRole, readonly StaffAssignableRole[]> = {
  owner: ["manager", "receptionist", "trainer"],
  manager: ["receptionist", "trainer"],
  receptionist: [],
  trainer: [],
  member: [],
};

export function canManageRole(actor: GymRole, target: GymRole): boolean {
  return (MANAGEABLE_ROLES[actor] as readonly GymRole[]).includes(target);
}

export const ROLE_LABELS = {
  owner: "Owner",
  manager: "Manager",
  receptionist: "Receptionist",
  trainer: "Trainer",
  member: "Member",
} as const;

/** Today's date as YYYY-MM-DD in the device's local time zone. */
export function localIsoDate(date: Date = new Date()): string {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}
