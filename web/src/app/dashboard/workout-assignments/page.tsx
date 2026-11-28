"use client";

import {
  ASSIGNMENT_KIND_LABELS,
  ASSIGNMENT_STATUS_LABELS,
  hasPermission,
  type AssignmentListParams,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Alert, Badge, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;
const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";
const ASSIGNMENT_TONES = { active: "green", paused: "amber", ended: "neutral" } as const;

export default function AssignmentsPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading assignments…" />}>
      <AssignmentsList />
    </Suspense>
  );
}

function AssignmentsList() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const search = useSearchParams();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "workouts:read");
  const canManage = hasPermission(activeMembership, "workouts:manage");
  const canReadTrainers = hasPermission(activeMembership, "trainers:read");
  const memberId = search.get("member_id") ?? undefined;
  const planId = search.get("plan_id") ?? undefined;
  const [status, setStatus] = useState<NonNullable<AssignmentListParams["status"]> | "">("open");
  const [trainerId, setTrainerId] = useState("");
  const [offset, setOffset] = useState(0);

  const params: AssignmentListParams = {
    status: status || undefined,
    trainer_id: trainerId || undefined,
    member_id: memberId,
    plan_id: planId,
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `assignments:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.workoutAssignments.list(gymId, params),
  );
  const trainers = useApiData(canRead && canReadTrainers ? `assignment-trainers:${gymId}` : null, () =>
    api.trainers.list(gymId, { status: "active", limit: 100 }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to workout assignments.</Alert>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Workout assignments</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Plans given to members. Each assignment keeps the exact published version it was given.
          </p>
        </div>
        {canManage && (
          <Link href={`/dashboard/workout-assignments/new${memberId ? `?member_id=${memberId}` : ""}`}
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            Assign plan
          </Link>
        )}
      </div>
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <label>
            <span className="sr-only">Status</span>
            <select value={status} className={selectClass}
              onChange={(e) => { setStatus(e.target.value as typeof status); setOffset(0); }}>
              <option value="open">Active and paused</option>
              <option value="">All</option>
              {Object.entries(ASSIGNMENT_STATUS_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          {canReadTrainers && (
            <label>
              <span className="sr-only">Trainer</span>
              <select value={trainerId} className={selectClass} onChange={(e) => { setTrainerId(e.target.value); setOffset(0); }}>
                <option value="">Any trainer</option>
                {trainers.data?.items.map((t) => <option key={t.id} value={t.id}>{t.full_name}</option>)}
              </select>
            </label>
          )}
          {(memberId || planId) && (
            <button type="button" className="text-sm text-emerald-700 underline dark:text-emerald-400"
              onClick={() => router.push("/dashboard/workout-assignments")}>
              Clear {memberId ? "member" : "plan"} filter
            </button>
          )}
        </div>
        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading assignments…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">No assignments match these filters.</p>
          ) : (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Member</th>
                    <th scope="col" className="px-6 py-2">Plan</th>
                    <th scope="col" className="px-6 py-2">Trainer</th>
                    <th scope="col" className="px-6 py-2">Status</th>
                    <th scope="col" className="px-6 py-2">Period</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data?.items.map((a) => (
                    <tr key={a.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/workout-assignments/${a.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                          {a.member.full_name}
                        </Link>
                        <p className="font-mono text-xs text-zinc-500">{a.member.member_code}</p>
                      </td>
                      <td className="px-6 py-3">
                        {a.plan.version_name} <span className="text-xs text-zinc-500">v{a.plan.version}</span>
                        {a.plan.newer_version_available && <span className="ml-1"><Badge tone="blue">v{a.plan.latest_version} available</Badge></span>}
                        <p className="text-xs text-zinc-500">{ASSIGNMENT_KIND_LABELS[a.kind]}</p>
                      </td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{a.trainer?.full_name ?? "—"}</td>
                      <td className="px-6 py-3"><Badge tone={ASSIGNMENT_TONES[a.status]}>{ASSIGNMENT_STATUS_LABELS[a.status]}</Badge></td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDate(a.start_date)} – {formatDate(a.end_date)}</td>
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
