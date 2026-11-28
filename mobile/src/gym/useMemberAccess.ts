import { useGym } from "./GymProvider";

/**
 * True for member-app logins (linked to a member record). Owners and managers hold every
 * permission, including self:workouts, but have no member record, so self-service screens
 * must check this rather than the permission alone. The API enforces the same rule.
 */
export function useMemberAccess(): boolean {
  const { can, activeMembership } = useGym();
  return can("self:workouts") && Boolean(activeMembership?.member_id);
}
