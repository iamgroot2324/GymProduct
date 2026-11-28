"use client";

import { describeError, hasPermission, type GymMember } from "@gymnexus/api-client";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { SlotPicker } from "@/components/sessions/SlotPicker";
import { Alert, Button, Card, SelectField, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { toZonedInputValue, zonedInputToIso } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** Staff booking: trainer, member, a free slot (or a manual time), optional manager override. */
export default function BookSessionPage() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canManage = hasPermission(activeMembership, "sessions:manage");
  const canOverride = hasPermission(activeMembership, "sessions:override");
  const canReadTrainers = hasPermission(activeMembership, "trainers:read");
  const isTrainer = activeMembership?.role === "trainer";

  const [trainerId, setTrainerId] = useState("");
  const [member, setMember] = useState<GymMember | null>(null);
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<GymMember[]>([]);
  const [duration, setDuration] = useState(60);
  const [localStart, setLocalStart] = useState("");
  const [notes, setNotes] = useState("");
  const [overrideReason, setOverrideReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const trainers = useApiData(canManage && canReadTrainers ? `book-trainers:${gymId}` : null, () =>
    api.trainers.list(gymId, { status: "active", limit: 100 }),
  );
  const mine = useApiData(canManage && isTrainer ? `book-me:${gymId}` : null, () => api.trainers.mine(gymId));
  const effectiveTrainer = isTrainer ? (mine.data?.trainer.id ?? "") : trainerId;

  useEffect(() => {
    const term = search.trim();
    if (!gymId || term.length < 2) return;
    let active = true;
    const timer = setTimeout(() => {
      api.members.list(gymId, { q: term, status: "active", limit: 8 }).then(
        (page) => active && setResults(page.items),
        () => active && setResults([]),
      );
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [gymId, search]);

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Your role does not allow booking sessions.</Alert>;
  const startIso = localStart ? zonedInputToIso(localStart, tz) : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!effectiveTrainer || !member || !startIso) {
      setError("Choose a trainer, a member and a start time.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const session = await api.trainingSessions.book(gymId, {
        trainer_id: effectiveTrainer,
        member_id: member.id,
        starts_at: startIso,
        duration_minutes: duration,
        notes: notes.trim() || null,
        override_reason: canOverride && overrideReason.trim() ? overrideReason.trim() : null,
      });
      router.push(`/dashboard/training-sessions/${session.id}`);
    } catch (err) {
      setError(describeError(err));
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Book a training session</h1>
      <Card description={`Times are in the gym's time zone (${tz}).`}>
        <form onSubmit={submit} className="space-y-5" noValidate>
          {error && <Alert tone="error">{error}</Alert>}
          <div className="grid gap-4 sm:grid-cols-2">
            {!isTrainer && (
              <SelectField label="Trainer" name="trainer_id" value={trainerId}
                options={[{ value: "", label: "Choose a trainer" }, ...(trainers.data?.items ?? []).map((t) => ({ value: t.id, label: t.full_name }))]}
                onChange={(e) => { setTrainerId(e.target.value); setLocalStart(""); }} />
            )}
            <SelectField label="Duration" name="duration" value={String(duration)}
              options={[30, 45, 60, 90, 120].map((m) => ({ value: String(m), label: `${m} minutes` }))}
              onChange={(e) => { setDuration(Number(e.target.value)); setLocalStart(""); }} />
          </div>
          <div>
            <p className="mb-1 text-sm font-medium">Member{isTrainer ? " (members assigned to you)" : ""}</p>
            {member ? (
              <div className="flex items-center justify-between rounded-md border border-zinc-200 px-3 py-2 text-sm dark:border-zinc-700">
                <span>{member.full_name} <span className="font-mono text-xs text-zinc-500">{member.member_code}</span></span>
                <Button variant="ghost" onClick={() => setMember(null)}>Change</Button>
              </div>
            ) : (
              <>
                <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search members"
                  placeholder="Search active members…"
                  className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
                {search.trim().length >= 2 && (
                  <ul className="mt-1 divide-y divide-zinc-100 rounded-md border border-zinc-200 text-sm dark:divide-zinc-800 dark:border-zinc-700">
                    {results.length === 0 && <li className="px-3 py-2 text-zinc-500">No members found.</li>}
                    {results.map((m) => (
                      <li key={m.id}>
                        <button type="button" className="w-full px-3 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800" onClick={() => setMember(m)}>
                          {m.full_name} <span className="font-mono text-xs text-zinc-500">{m.member_code}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
          {effectiveTrainer && (
            <div>
              <p className="mb-2 text-sm font-medium">Free times</p>
              <SlotPicker gymId={gymId} trainerId={effectiveTrainer} duration={duration} timezone={tz}
                selected={startIso} onPick={(iso) => setLocalStart(toZonedInputValue(iso, tz))} />
            </div>
          )}
          <TextField label="Start (gym time)" name="starts_at" type="datetime-local" step={300} value={localStart}
            hint="Pick a free time above or enter one; availability is checked again when booking."
            onChange={(e) => setLocalStart(e.target.value)} />
          <TextAreaField label="Notes" name="notes" rows={2} maxLength={1000} value={notes} onChange={(e) => setNotes(e.target.value)} />
          {canOverride && (
            <TextField label="Override reason (managers only)" name="override_reason" maxLength={300} value={overrideReason}
              hint="Only needed to book outside the trainer's hours or time off. It is recorded in the audit log. Overlapping sessions are never allowed."
              onChange={(e) => setOverrideReason(e.target.value)} />
          )}
          <div className="flex justify-end">
            <Button type="submit" loading={busy}>Book session</Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
