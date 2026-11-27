import { hasPermission, type Membership, type Permission } from "@gymnexus/api-client";
import * as SecureStore from "expo-secure-store";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { useAuth } from "../auth/AuthProvider";

/**
 * The gym the signed-in user is currently working in. The choice is only a UI preference:
 * the API re-checks membership and permissions on every request.
 */
const ACTIVE_GYM_KEY = "gymnexus.activeGymId";

interface GymContextValue {
  /** Memberships that can currently be used (active membership in an active gym). */
  memberships: Membership[];
  activeMembership: Membership | null;
  gymId: string | null;
  selectGym: (gymId: string) => void;
  can: (permission: Permission) => boolean;
}

const GymContext = createContext<GymContextValue | null>(null);

export function GymProvider({ children }: { children: ReactNode }) {
  const { memberships } = useAuth();
  const [preferredGymId, setPreferredGymId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    SecureStore.getItemAsync(ACTIVE_GYM_KEY)
      .then((value) => {
        if (active) setPreferredGymId(value);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const usable = useMemo(
    () => memberships.filter((m) => m.status === "active" && m.gym.status === "active"),
    [memberships],
  );
  const activeMembership = usable.find((m) => m.gym.id === preferredGymId) ?? usable[0] ?? null;

  const selectGym = useCallback((gymId: string) => {
    setPreferredGymId(gymId);
    SecureStore.setItemAsync(ACTIVE_GYM_KEY, gymId).catch(() => undefined);
  }, []);

  const value = useMemo<GymContextValue>(
    () => ({
      memberships: usable,
      activeMembership,
      gymId: activeMembership?.gym.id ?? null,
      selectGym,
      can: (permission) => hasPermission(activeMembership, permission),
    }),
    [usable, activeMembership, selectGym],
  );

  return <GymContext.Provider value={value}>{children}</GymContext.Provider>;
}

export function useGym(): GymContextValue {
  const context = useContext(GymContext);
  if (!context) throw new Error("useGym must be used inside <GymProvider>.");
  return context;
}
