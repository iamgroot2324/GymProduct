import type { Permission } from "@gymnexus/api-client";

export const PERMISSION_LABELS: Record<Permission, string> = {
  "gym:read": "View gym profile",
  "gym:update": "Edit gym profile",
  "staff:read": "View team",
  "staff:invite": "Invite staff",
  "staff:manage": "Manage staff roles",
  "audit:read": "View audit log",
};
