"use client";

import {
  DIFFICULTY_LABELS,
  PLAN_STATUS_LABELS,
  WORKOUT_GOAL_LABELS,
  hasPermission,
  type WorkoutPlanListParams,
  type PlanStatus,
  type WorkoutGoal,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert, Badge, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;
const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";
const STATUS_TONES = { draft: "amber", published: "green", archived: "neutral" } as const;

export default function WorkoutPlansPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "workouts:read");
  const canManage = hasPermission(activeMembership, "workouts:manage");

  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<PlanStatus | "">("");
  const [goal, setGoal] = useState<WorkoutGoal | "">("");
  const [sort, setSort] = useState<NonNullable<WorkoutPlanListParams["sort"]>>("-updated_at");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const params: WorkoutPlanListParams = {
    q: q || undefined,
    status: status || undefined,
    goal: goal || undefined,
    sort,
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `plans:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.workoutPlans.list(gymId, params),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to workout plans.</Alert>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Workout plans</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Reusable programmes. Published versions never change; edits create a new version.
          </p>
        </div>
        {canManage && (
          <Link href="/dashboard/workout-plans/new"
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            New plan
          </Link>
        )}
      </div>
      <Card>
        <div className="flex flex-wrap gap-3">
          <label className="min-w-56 flex-1">
            <span className="sr-only">Search plans</span>
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search plan name…"
              className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <label>
            <span className="sr-only">Status</span>
            <select value={status} className={selectClass} onChange={(e) => { setStatus(e.target.value as PlanStatus | ""); setOffset(0); }}>
              <option value="">Draft and published</option>
              {Object.entries(PLAN_STATUS_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Goal</span>
            <select value={goal} className={selectClass} onChange={(e) => { setGoal(e.target.value as WorkoutGoal | ""); setOffset(0); }}>
              <option value="">Any goal</option>
              {Object.entries(WORKOUT_GOAL_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Sort by</span>
            <select value={sort} className={selectClass} onChange={(e) => setSort(e.target.value as NonNullable<WorkoutPlanListParams["sort"]>)}>
              <option value="-updated_at">Recently changed</option>
              <option value="name">Name A–Z</option>
              <option value="-name">Name Z–A</option>
              <option value="-created_at">Newest</option>
            </select>
          </label>
        </div>
        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading plans…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">
              {q || status || goal ? "No plans match these filters." : "No workout plans yet."}
            </p>
          ) : (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Plan</th>
                    <th scope="col" className="px-6 py-2">Goal</th>
                    <th scope="col" className="px-6 py-2">Status</th>
                    <th scope="col" className="px-6 py-2">Owner</th>
                    <th scope="col" className="px-6 py-2">Updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data?.items.map((p) => (
                    <tr key={p.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/workout-plans/${p.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                          {p.name}
                        </Link>
                        <p className="text-xs text-zinc-500">{DIFFICULTY_LABELS[p.difficulty]}{p.current_version ? ` · v${p.current_version}` : ""}</p>
                      </td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{WORKOUT_GOAL_LABELS[p.goal]}</td>
                      <td className="px-6 py-3">
                        <Badge tone={STATUS_TONES[p.status]}>{PLAN_STATUS_LABELS[p.status]}</Badge>
                        {p.status === "published" && p.has_draft && <span className="ml-1"><Badge tone="amber">Unpublished changes</Badge></span>}
                      </td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{p.owner_trainer?.full_name ?? "Gym"}</td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDate(p.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
