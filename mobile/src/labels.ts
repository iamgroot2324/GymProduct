import type { Permission } from "@gymnexus/api-client";

export const PERMISSION_LABELS: Record<Permission, string> = {
  "gym:read": "View gym profile",
  "gym:update": "Edit gym profile",
  "staff:read": "View team",
  "staff:invite": "Invite staff",
  "staff:manage": "Manage staff roles",
  "audit:read": "View audit log",
  "members:read": "View members",
  "members:read_contact": "See member contact details",
  "members:create": "Register members",
  "members:update": "Edit members",
  "members:manage_status": "Suspend / deactivate members",
  "members:notes": "Private member notes",
  "plans:read": "View plans",
  "plans:manage": "Manage plans",
  "subscriptions:read": "View subscriptions",
  "subscriptions:create": "Assign and renew plans",
  "subscriptions:cancel": "Cancel subscriptions",
};
