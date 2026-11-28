"use client";

import {
  WEEKDAYS,
  describeError,
  formatInGymTime,
  hasPermission,
  type AvailabilitySlot,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Alert, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { zonedInputToIso } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const hhmm = (value: string) => value.slice(0, 5);
const inputClass =
  "rounded-md border border-zinc-300 bg-white px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900";

/** Weekly working hours (gym-local) and unavailable periods. Managers edit any trainer;
 * a trainer edits their own (the API enforces both). */
export function AvailabilityEditor() {
  const { trainerId } = useParams<{ trainerId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const timezone = activeMembership?.gym.timezone ?? "UTC";

  const trainer = useApiData(gymId ? `trainer:${trainerId}` : null, () => api.trainers.get(gymId, trainerId));
  const availability = useApiData(gymId ? `availability:${trainerId}` : null, () =>
    api.trainers.availability(gymId, trainerId),
  );
  const timeOff = useApiData(gymId ? `time-off:${trainerId}` : null, () => api.trainers.timeOff(gymId, trainerId));

  const [draft, setDraft] = useState<AvailabilitySlot[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [offStart, setOffStart] = useState("");
  const [offEnd, setOffEnd] = useState("");
  const [offReason, setOffReason] = useState("");

  if (!activeMembership) return null;
  if ((trainer.loading && !trainer.data) || (availability.loading && !availability.data)) {
    return <FullPageSpinner label="Loading availability…" />;
  }
  if (trainer.error || availability.error || !trainer.data || !availability.data) {
    return <Alert tone="error">{trainer.error ?? availability.error ?? "Trainer not found."}</Alert>;
  }
  const isSelf = trainer.data.account.state === "linked" && activeMembership.role === "trainer";
  const canEdit =
    hasPermission(activeMembership, "trainers:manage") || (isSelf && trainer.data.employment_status === "active");
  const slots = draft ?? availability.data.slots.map((s) => ({ ...s, start_time: hhmm(s.start_time), end_time: hhmm(s.end_time) }));

  function setSlot(index: number, patch: Partial<AvailabilitySlot>) {
    setDraft(slots.map((slot, i) => (i === index ? { ...slot, ...patch } : slot)));
  }

  async function act(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      return true;
    } catch (err) {
      setError(describeError(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function saveHours() {
    const ok = await act(() => api.trainers.setAvailability(gymId, trainerId, slots), "Working hours saved.");
    if (ok) {
      setDraft(null);
      availability.reload();
    }
  }

  async function addTimeOff(event: FormEvent) {
    event.preventDefault();
    const startsAt = zonedInputToIso(offStart, timezone);
    const endsAt = zonedInputToIso(offEnd, timezone);
    if (!startsAt || !endsAt) {
      setError("Enter a valid start and end.");
      return;
    }
    const ok = await act(
      () => api.trainers.addTimeOff(gymId, trainerId, { starts_at: startsAt, ends_at: endsAt, reason: offReason.trim() || null }),
      "Unavailable period added.",
    );
    if (ok) {
      setOffStart("");
      setOffEnd("");
      setOffReason("");
      timeOff.reload();
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <Link href={isSelf ? "/dashboard/trainers/me" : `/dashboard/trainers/${trainerId}`} className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">
          ← {trainer.data.full_name}
        </Link>
        <h1 className="mt-1 text-2xl font-bold tracking-tight">Availability</h1>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">Times are in the gym&apos;s time zone ({availability.data.timezone}).</p>
      </div>
      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}

      <Card title="Weekly working hours">
        {slots.length === 0 && <p className="mb-3 text-sm text-zinc-500">No working hours set.</p>}
        <ul className="space-y-2">
          {slots.map((slot, index) => (
            <li key={index} className="flex flex-wrap items-center gap-2 text-sm">
              <select aria-label="Weekday" value={slot.weekday} disabled={!canEdit} className={inputClass}
                onChange={(e) => setSlot(index, { weekday: Number(e.target.value) })}>
                {WEEKDAYS.map((day, i) => <option key={day} value={i + 1}>{day}</option>)}
              </select>
              <input aria-label="Start time" type="time" step={300} value={slot.start_time} disabled={!canEdit} className={inputClass}
                onChange={(e) => setSlot(index, { start_time: e.target.value })} />
              <span>to</span>
              <input aria-label="End time" type="time" step={300} value={slot.end_time} disabled={!canEdit} className={inputClass}
                onChange={(e) => setSlot(index, { end_time: e.target.value })} />
              {canEdit && (
                <Button variant="ghost" onClick={() => setDraft(slots.filter((_, i) => i !== index))}>Remove</Button>
              )}
            </li>
          ))}
        </ul>
        {canEdit && (
          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setDraft([...slots, { weekday: 1, start_time: "06:00", end_time: "10:00" }])}>
              Add hours
            </Button>
            <Button loading={busy} disabled={draft === null} onClick={saveHours}>Save working hours</Button>
            {draft !== null && <Button variant="ghost" onClick={() => setDraft(null)}>Discard changes</Button>}
          </div>
        )}
      </Card>

      <Card title="Unavailable periods" description="Holidays, courses or other time away. Sessions cannot be booked in these periods.">
        {timeOff.error && <Alert tone="error">{timeOff.error}</Alert>}
        {timeOff.data && timeOff.data.length === 0 && <p className="text-sm text-zinc-500">No upcoming unavailable periods.</p>}
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {timeOff.data?.map((p) => (
            <li key={p.id} className="flex items-center justify-between py-2">
              <span>
                {formatInGymTime(p.starts_at, timezone)} – {formatInGymTime(p.ends_at, timezone)}
                {p.reason && <span className="text-zinc-500"> · {p.reason}</span>}
              </span>
              {canEdit && (
                <Button variant="ghost" onClick={() => {
                  void act(() => api.trainers.removeTimeOff(gymId, trainerId, p.id), "Unavailable period removed.")
                    .then((ok) => ok && timeOff.reload());
                }}>
                  Remove
                </Button>
              )}
            </li>
          ))}
        </ul>
        {canEdit && (
          <form onSubmit={addTimeOff} className="mt-4 grid gap-3 sm:grid-cols-[1fr_1fr_2fr_auto] sm:items-end">
            <TextField label="From" name="off_start" type="datetime-local" required value={offStart} onChange={(e) => setOffStart(e.target.value)} />
            <TextField label="Until" name="off_end" type="datetime-local" required value={offEnd} onChange={(e) => setOffEnd(e.target.value)} />
            <TextField label="Reason (optional)" name="off_reason" maxLength={300} value={offReason} onChange={(e) => setOffReason(e.target.value)} />
            <Button type="submit" loading={busy}>Add</Button>
          </form>
        )}
      </Card>
    </div>
  );
}
