"use client";

import {
  EMPLOYMENT_STATUS_LABELS,
  hasPermission,
  type EmploymentStatus,
  type TrainerListParams,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { EMPLOYMENT_TONES } from "@/components/trainers/TrainerForm";
import { Alert, Badge, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;
const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";
const ACCOUNT_LABELS = { linked: "Login linked", invited: "Invited", not_linked: "No login" } as const;

export default function TrainersPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "trainers:read");
  const canManage = hasPermission(activeMembership, "trainers:manage");

  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [specialization, setSpecialization] = useState("");
  const [status, setStatus] = useState<EmploymentStatus | "">("");
  const [sort, setSort] = useState<NonNullable<TrainerListParams["sort"]>>("name");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const params: TrainerListParams = {
    q: q || undefined,
    specialization: specialization.trim() || undefined,
    status: status || undefined,
    sort,
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `trainers:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.trainers.list(gymId, params),
  );

  if (!activeMembership) return null;
  if (!canRead) {
    return (
      <Alert tone="warning">
        Your role does not include access to the trainer list.
        {activeMembership.role === "trainer" && (
          <> See <Link href="/dashboard/trainers/me" className="underline">your trainer dashboard</Link>.</>
        )}
      </Alert>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Trainers</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">Coaching staff, their availability and assigned members.</p>
        </div>
        {canManage && (
          <Link href="/dashboard/trainers/new"
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            Add trainer
          </Link>
        )}
      </div>

      <Card>
        <div className="flex flex-wrap gap-3">
          <label className="min-w-56 flex-1">
            <span className="sr-only">Search trainers</span>
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)}
              placeholder="Search name or email…"
              className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <label>
            <span className="sr-only">Specialization</span>
            <input value={specialization} placeholder="Specialization"
              onChange={(e) => { setSpecialization(e.target.value); setOffset(0); }}
              className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <label>
            <span className="sr-only">Status</span>
            <select value={status} className={selectClass}
              onChange={(e) => { setStatus(e.target.value as EmploymentStatus | ""); setOffset(0); }}>
              <option value="">All statuses</option>
              {Object.entries(EMPLOYMENT_STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Sort by</span>
            <select value={sort} className={selectClass}
              onChange={(e) => setSort(e.target.value as NonNullable<TrainerListParams["sort"]>)}>
              <option value="name">Name A–Z</option>
              <option value="-name">Name Z–A</option>
              <option value="-joining_date">Joined (latest)</option>
              <option value="joining_date">Joined (earliest)</option>
              <option value="-created_at">Recently added</option>
            </select>
          </label>
        </div>

        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading trainers…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">
              {q || status || specialization ? "No trainers match these filters." : "No trainers yet."}
            </p>
          ) : (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Trainer</th>
                    <th scope="col" className="px-6 py-2">Specializations</th>
                    <th scope="col" className="px-6 py-2">Status</th>
                    <th scope="col" className="px-6 py-2">Members</th>
                    <th scope="col" className="px-6 py-2">Joined</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data?.items.map((t) => (
                    <tr key={t.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/trainers/${t.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                          {t.full_name}
                        </Link>
                        <p className="text-xs text-zinc-500">{t.email} · {ACCOUNT_LABELS[t.account.state]}</p>
                      </td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{t.specializations.join(", ") || "—"}</td>
                      <td className="px-6 py-3">
                        <Badge tone={EMPLOYMENT_TONES[t.employment_status]}>{EMPLOYMENT_STATUS_LABELS[t.employment_status]}</Badge>
                      </td>
                      <td className="px-6 py-3">{t.active_members}</td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDate(t.joining_date)}</td>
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
