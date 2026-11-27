export * from "./client";
export * from "./errors";
export * from "./types";
export * from "./validation";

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
