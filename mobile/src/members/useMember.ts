import { describeError, type GymMember, type Subscription } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";

import { api } from "../auth/session";

/** Loads a member (and, when allowed, their subscription history) whenever the screen
 * gains focus, so returning from "Edit" or "Assign plan" shows fresh data. */
export function useMember(gymId: string | null, memberId: string, withHistory: boolean) {
  const [member, setMember] = useState<GymMember | null>(null);
  const [history, setHistory] = useState<Subscription[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    if (!gymId) return;
    try {
      const [loaded, subscriptions] = await Promise.all([
        api.members.get(gymId, memberId),
        withHistory ? api.members.subscriptions(gymId, memberId) : Promise.resolve([]),
      ]);
      setMember(loaded);
      setHistory(subscriptions);
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setLoading(false);
    }
  }, [gymId, memberId, withHistory]);

  useFocusEffect(
    useCallback(() => {
      void reload();
    }, [reload]),
  );

  return { member, history, error, loading, reload, setMember };
}
