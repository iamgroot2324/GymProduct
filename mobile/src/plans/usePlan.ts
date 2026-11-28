import { describeError, type PlanContent, type WorkoutPlanDetail } from "@gymnexus/api-client";
import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";

import { api } from "../auth/session";

/** Load a workout plan; `shown` is the published version, or the draft if never published. */
export function usePlan(gymId: string | null, planId: string | undefined) {
  const [plan, setPlan] = useState<WorkoutPlanDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    if (!gymId || !planId) return;
    try {
      setPlan(await api.workoutPlans.get(gymId, planId));
      setError(null);
    } catch (loadError) {
      setError(describeError(loadError));
    } finally {
      setRefreshing(false);
    }
  }, [gymId, planId]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  const shown: PlanContent | null = plan ? (plan.published?.content ?? plan.draft) : null;
  const refresh = () => {
    setRefreshing(true);
    void load();
  };
  return { plan, shown, error, refreshing, refresh };
}
