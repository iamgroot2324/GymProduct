"use client";

import { formatInGymTime, hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";

import { PlanContentView } from "@/components/plans/PlanContentView";
import { Alert, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** One published version exactly as it was published. */
export function VersionView() {
  const { planId, version } = useParams<{ planId: string; version: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "workouts:read");
  const number = Number(version);
  const data = useApiData(gymId && canRead && number > 0 ? `plan-version:${planId}:${number}` : null, () =>
    api.workoutPlans.version(gymId, planId, number),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to workout plans.</Alert>;
  if (!(number > 0)) return <Alert tone="error">Invalid version.</Alert>;
  if (data.loading && !data.data) return <FullPageSpinner label="Loading version…" />;
  if (data.error || !data.data) return <Alert tone="error">{data.error ?? "Version not found."}</Alert>;
  const v = data.data;
  return (
    <div className="space-y-6">
      <Link href={`/dashboard/workout-plans/${planId}`} className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Plan</Link>
      <div>
        <h1 className="text-2xl font-bold tracking-tight">{v.name} · version {v.version}</h1>
        <p className="text-sm text-zinc-500">
          Published {formatInGymTime(v.created_at, activeMembership.gym.timezone)}{v.created_by_name ? ` by ${v.created_by_name}` : ""}. Published versions never change.
        </p>
      </div>
      <PlanContentView content={v.content} />
    </div>
  );
}
