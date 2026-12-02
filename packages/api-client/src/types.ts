/**
 * API contract for GymNexus /api/v1, mirroring the backend Pydantic schemas
 * (backend/app/schemas). Dates are ISO-8601 strings; ids are UUID strings.
 */

export type ClientType = "web" | "mobile";

export type GymRole = "owner" | "manager" | "receptionist" | "trainer" | "member";
export type StaffAssignableRole = "manager" | "receptionist" | "trainer";
export type Permission =
  | "gym:read"
  | "gym:update"
  | "staff:read"
  | "staff:invite"
  | "staff:manage"
  | "audit:read"
  | "members:read"
  | "members:read_contact"
  | "members:create"
  | "members:update"
  | "members:manage_status"
  | "members:notes"
  | "plans:read"
  | "plans:manage"
  | "subscriptions:read"
  | "subscriptions:create"
  | "subscriptions:cancel"
  | "payments:read"
  | "payments:record"
  | "payments:verify"
  | "payments:refund"
  | "invoices:read"
  | "invoices:manage"
  | "finance:read"
  | "finance:settings"
  | "notifications:read"
  | "attendance:read"
  | "attendance:check_in"
  | "attendance:manage"
  | "attendance:reports"
  | "self:attendance"
  | "trainers:read"
  | "trainers:manage"
  | "exercises:read"
  | "exercises:manage"
  | "workouts:read"
  | "workouts:manage"
  | "sessions:read"
  | "sessions:manage"
  | "sessions:override"
  | "self:workouts"
  | "ai:use"
  | "ai:admin"
  | "knowledge:manage";
export type GymStatus = "active" | "suspended";
export type MembershipStatus = "active" | "suspended";
export type InvitationStatus = "pending" | "accepted" | "revoked" | "expired";

// --- Errors -------------------------------------------------------------------------

export interface ApiErrorDetail {
  field: string | null;
  message: string;
  type: string | null;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: ApiErrorDetail[] | null;
    request_id: string | null;
  };
}

// --- Auth ---------------------------------------------------------------------------

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface RegisterRequest {
  full_name: string;
  email: string;
  password: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface TokenResponse {
  token_type: "bearer";
  access_token: string;
  expires_in: number;
  access_token_expires_at: string;
  /** Only returned to mobile clients; web clients get an HttpOnly cookie instead. */
  refresh_token: string | null;
  refresh_token_expires_at: string;
  user: User;
}

export interface GymSummary {
  id: string;
  organization_id: string;
  name: string;
  status: GymStatus;
  timezone: string;
  currency: string;
}

export interface Membership {
  id: string;
  role: GymRole;
  status: MembershipStatus;
  /** Computed by the server from the role. Use for UI only; the API always re-checks. */
  permissions: Permission[];
  gym: GymSummary;
  /** Member-app logins (role "member"): the linked member record. */
  member_id?: string | null;
}

export interface Organization {
  id: string;
  name: string;
  owner_user_id: string;
  created_at: string;
}

export interface MeResponse {
  user: User;
  memberships: Membership[];
  organization: Organization | null;
}

// --- Gyms & onboarding ------------------------------------------------------------------

export interface Gym {
  id: string;
  organization_id: string;
  name: string;
  timezone: string;
  currency: string;
  country_code: string | null;
  phone: string | null;
  email: string | null;
  address_line1: string | null;
  address_line2: string | null;
  city: string | null;
  state: string | null;
  postal_code: string | null;
  status: GymStatus;
  created_at: string;
  updated_at: string;
}

export interface GymCreate {
  name: string;
  timezone?: string;
  currency: string;
  country_code?: string | null;
  phone?: string | null;
  email?: string | null;
  address_line1?: string | null;
  address_line2?: string | null;
  city?: string | null;
  state?: string | null;
  postal_code?: string | null;
}

export type GymUpdate = Partial<GymCreate>;

export interface OnboardingRequest {
  organization_name: string;
  gym: GymCreate;
}

export interface OnboardingResponse {
  organization: Organization;
  gym: Gym;
  membership: Membership;
}

// --- Staff & invitations -------------------------------------------------------------------

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface PageParams {
  limit?: number;
  offset?: number;
}

export interface StaffMember {
  id: string;
  user: { id: string; full_name: string; email: string };
  role: GymRole;
  status: MembershipStatus;
  invited_by_user_id: string | null;
  joined_at: string;
}

export interface StaffUpdateRequest {
  role?: StaffAssignableRole;
  status?: MembershipStatus;
}

export interface Invitation {
  id: string;
  email: string;
  role: GymRole;
  status: InvitationStatus;
  expires_at: string;
  created_at: string;
  invited_by: { id: string; full_name: string } | null;
  accepted_at: string | null;
  revoked_at: string | null;
}

export interface InvitationCreateRequest {
  email: string;
  role: StaffAssignableRole;
}

export interface InvitationCreated {
  invitation: Invitation;
  /** Contains the secret token; returned only once. */
  invite_url: string;
  email_delivery: "queued" | "disabled";
}

export interface InvitationPreview {
  gym: GymSummary;
  email: string;
  role: GymRole;
  status: InvitationStatus;
  expires_at: string;
  invited_by_name: string | null;
}

export interface InvitationAccepted {
  membership: Membership;
}

// --- Audit & health ----------------------------------------------------------------------

export interface AuditLogEntry {
  id: string;
  occurred_at: string;
  action: string;
  actor: { id: string; full_name: string } | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
}

export interface Readiness {
  status: "ok" | "unavailable";
  checks: Record<string, "ok" | "error">;
}
