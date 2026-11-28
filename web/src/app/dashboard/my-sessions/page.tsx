"use client";

import {
  BOOKING_STATE_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
  type MySession,
} from "@gymnexus/api-client";
import { useState } from "react";

import { BOOKING_TONES, SlotPicker } from "@/components/sessions/SlotPicker";
import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** Member booking: choose a trainer and a free time; manage upcoming sessions. */
export default function MySessionsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const allowed = hasPermission(activeMembership, "self:workouts") && Boolean(activeMembership?.member_id);
  const [when, setWhen] = useState<"upcoming" | "past">("upcoming");
  const sessions = useApiData(allowed ? `my-sessions:${gymId}:${when}` : null, () => api.trainingSessions.mine(gymId, { when, limit: 50 }));
  const trainers = useApiData(allowed ? `bookable:${gymId}` : null, () => api.trainingSessions.bookableTrainers(gymId));
  const [trainerId, setTrainerId] = useState("");
  const [duration, setDuration] = useState(60);
  const [slot, setSlot] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [changing, setChanging] = useState<{ session: MySession; mode: "cancel" | "reschedule" } | null>(null);
  const [reason, setReason] = useState("");
  const [newSlot, setNewSlot] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">Session booking is available to member accounts.</Alert>;

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      setSlot(null);
      setChanging(null);
      setReason("");
      setNewSlot(null);
      sessions.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Personal training</h1>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}

      <Card title="Book a session" description={`Times in ${tz}. Your trainer confirms the booking. Changes are possible up to 2 hours before.`}>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label="Trainer" name="trainer" value={trainerId}
            options={[{ value: "", label: trainers.loading ? "Loading…" : "Choose a trainer" },
              ...(trainers.data ?? []).map((t) => ({ value: t.id, label: `${t.full_name}${t.specializations.length ? ` · ${t.specializations.join(", ")}` : ""}` }))]}
            onChange={(e) => { setTrainerId(e.target.value); setSlot(null); }} />
          <SelectField label="Duration" name="duration" value={String(duration)}
            options={[30, 45, 60, 90].map((m) => ({ value: String(m), label: `${m} minutes` }))}
            onChange={(e) => { setDuration(Number(e.target.value)); setSlot(null); }} />
        </div>
        {trainerId && (
          <div className="mt-4 space-y-3">
            <SlotPicker gymId={gymId} trainerId={trainerId} duration={duration} timezone={tz} selected={slot} onPick={setSlot} />
            <Button disabled={!slot} loading={busy} onClick={() => slot && void run(
              () => api.trainingSessions.myBook(gymId, { trainer_id: trainerId, starts_at: slot, duration_minutes: duration }),
              "Session requested. Your trainer will confirm it.",
            )}>
              {slot ? `Book ${formatInGymTime(slot, tz)}` : "Choose a time"}
            </Button>
          </div>
        )}
      </Card>

      <Card title="My sessions" actions={
        <div className="flex gap-1">
          {(["upcoming", "past"] as const).map((w) => (
            <Button key={w} variant={when === w ? "primary" : "secondary"} onClick={() => setWhen(w)}>{w === "upcoming" ? "Upcoming" : "Previous"}</Button>
          ))}
        </div>
      }>
        {sessions.error && <Alert tone="error">{sessions.error}</Alert>}
        {sessions.loading && !sessions.data ? (
          <FullPageSpinner label="Loading sessions…" />
        ) : sessions.data && sessions.data.items.length === 0 ? (
          <p className="text-sm text-zinc-500">{when === "upcoming" ? "No upcoming sessions." : "No previous sessions."}</p>
        ) : (
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {sessions.data?.items.map((s) => (
              <li key={s.id} className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <span className="font-medium">{formatInGymTime(s.starts_at, tz)}</span> · {s.duration_minutes} min with {s.trainer_name}
                  </span>
                  <span className="flex items-center gap-2">
                    <Badge tone={BOOKING_TONES[s.booking_state]}>{BOOKING_STATE_LABELS[s.booking_state]}</Badge>
                    {s.can_change && (
                      <>
                        <Button variant="ghost" onClick={() => { setChanging({ session: s, mode: "reschedule" }); setReason(""); setNewSlot(null); }}>Reschedule</Button>
                        <Button variant="ghost" onClick={() => { setChanging({ session: s, mode: "cancel" }); setReason(""); }}>Cancel</Button>
                      </>
                    )}
                  </span>
                </div>
                {s.cancel_reason && <p className="text-xs text-zinc-500">Cancelled: {s.cancel_reason}</p>}
                {changing?.session.id === s.id && (
                  <div className="mt-3 space-y-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-700">
                    {changing.mode === "reschedule" && (
                      <SlotPicker gymId={gymId} trainerId={s.trainer_id} duration={s.duration_minutes} timezone={tz}
                        selected={newSlot} onPick={setNewSlot} />
                    )}
                    <TextField label={changing.mode === "cancel" ? "Reason (required)" : "Reason (optional)"} name="reason"
                      value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
                    <div className="flex gap-2">
                      {changing.mode === "cancel" ? (
                        <Button variant="danger" loading={busy} disabled={reason.trim().length < 3}
                          onClick={() => void run(() => api.trainingSessions.myCancel(gymId, s.id, reason.trim()), "Session cancelled.")}>
                          Cancel session
                        </Button>
                      ) : (
                        <Button loading={busy} disabled={!newSlot}
                          onClick={() => newSlot && void run(() => api.trainingSessions.myReschedule(gymId, s.id, {
                            starts_at: newSlot, duration_minutes: s.duration_minutes, reason: reason.trim() || null,
                          }), "Session moved. Your trainer will confirm the new time.")}>
                          Move session
                        </Button>
                      )}
                      <Button variant="ghost" onClick={() => setChanging(null)}>Back</Button>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
