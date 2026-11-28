"use client";

import {
  BOOKING_STATE_LABELS,
  formatInGymTime,
  hasPermission,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { BOOKING_TONES } from "@/components/sessions/SlotPicker";
import { Alert, Badge, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { gymToday, shiftDate, zonedInputToIso } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

function mondayOf(isoDate: string): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  const weekday = (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7; // 0 = Monday
  return shiftDate(isoDate, -weekday);
}

/** Weekly schedule (gym time zone). Trainers see only their own sessions. */
export default function SchedulePage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "sessions:read");
  const canManage = hasPermission(activeMembership, "sessions:manage");
  const canReadTrainers = hasPermission(activeMembership, "trainers:read");
  const [week, setWeek] = useState(() => mondayOf(gymToday(tz)));
  const [trainerId, setTrainerId] = useState("");
  const from = zonedInputToIso(`${week}T00:00`, tz) ?? undefined;
  const to = zonedInputToIso(`${shiftDate(week, 7)}T00:00`, tz) ?? undefined;

  const sessions = useApiData(canRead ? `schedule:${gymId}:${week}:${trainerId}` : null, () =>
    api.trainingSessions.list(gymId, { when: "all", date_from: from, date_to: to, trainer_id: trainerId || undefined, limit: 100 }),
  );
  const trainers = useApiData(canRead && canReadTrainers ? `schedule-trainers:${gymId}` : null, () =>
    api.trainers.list(gymId, { limit: 100 }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to the training schedule.</Alert>;

  const days = Array.from({ length: 7 }, (_, i) => shiftDate(week, i));
  const byDay = new Map<string, NonNullable<typeof sessions.data>["items"]>();
  for (const s of sessions.data?.items ?? []) {
    const local = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(s.starts_at));
    byDay.set(local, [...(byDay.get(local) ?? []), s]);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Training schedule</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">Times in {tz}.</p>
        </div>
        {canManage && (
          <Link href="/dashboard/training-sessions/new"
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            Book session
          </Link>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" onClick={() => setWeek(shiftDate(week, -7))}>← Previous week</Button>
        <Button variant="secondary" onClick={() => setWeek(mondayOf(gymToday(tz)))}>This week</Button>
        <Button variant="secondary" onClick={() => setWeek(shiftDate(week, 7))}>Next week →</Button>
        {canReadTrainers && (
          <select value={trainerId} onChange={(e) => setTrainerId(e.target.value)} className={selectClass} aria-label="Trainer">
            <option value="">All trainers</option>
            {trainers.data?.items.map((t) => <option key={t.id} value={t.id}>{t.full_name}</option>)}
          </select>
        )}
      </div>
      {sessions.error && <Alert tone="error">{sessions.error}</Alert>}
      {sessions.loading && !sessions.data ? (
        <FullPageSpinner label="Loading schedule…" />
      ) : (
        <div className="grid gap-3 md:grid-cols-7">
          {days.map((day) => (
            <Card key={day} title={new Date(`${day}T12:00:00Z`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" })}>
              {(byDay.get(day) ?? []).length === 0 ? (
                <p className="text-xs text-zinc-400">No sessions</p>
              ) : (
                <ul className="space-y-2">
                  {(byDay.get(day) ?? []).map((s) => (
                    <li key={s.id}>
                      <Link href={`/dashboard/training-sessions/${s.id}`}
                        className="block rounded-md border border-zinc-200 p-2 text-xs hover:border-emerald-500 dark:border-zinc-700">
                        <span className="font-semibold">{formatInGymTime(s.starts_at, tz, { timeOnly: true })}–{formatInGymTime(s.ends_at, tz, { timeOnly: true })}</span>
                        <span className="block">{s.member.full_name}</span>
                        <span className="block text-zinc-500">{s.trainer.full_name}</span>
                        <span className="mt-1 inline-block"><Badge tone={BOOKING_TONES[s.booking_state]}>{BOOKING_STATE_LABELS[s.booking_state]}</Badge></span>
                        {s.outside_availability && <span className="ml-1 inline-block"><Badge tone="amber">Override</Badge></span>}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
