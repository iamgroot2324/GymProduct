"use client";

import { formatInGymTime } from "@gymnexus/api-client";

import { Alert, Button, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApiData } from "@/lib/use-api-data";

/** Free slots of a trainer for the next two weeks (the server re-checks on booking). */
export function SlotPicker({ gymId, trainerId, duration, timezone, selected, onPick }: {
  gymId: string;
  trainerId: string;
  duration: number;
  timezone: string;
  selected: string | null;
  onPick: (startsAt: string) => void;
}) {
  const slots = useApiData(trainerId ? `slots:${trainerId}:${duration}` : null, () =>
    api.trainingSessions.slots(gymId, { trainer_id: trainerId, duration_minutes: duration, step_minutes: 30 }),
  );
  if (!trainerId) return null;
  if (slots.loading && !slots.data) return <FullPageSpinner label="Finding free times…" />;
  if (slots.error) return <Alert tone="error">{slots.error}</Alert>;
  const list = slots.data?.slots ?? [];
  if (list.length === 0) return <p className="text-sm text-zinc-500">No free times in the next two weeks.</p>;
  const byDay = new Map<string, typeof list>();
  for (const slot of list) {
    const day = formatInGymTime(slot.starts_at, timezone, { dateOnly: true });
    byDay.set(day, [...(byDay.get(day) ?? []), slot]);
  }
  return (
    <div className="max-h-72 space-y-3 overflow-y-auto pr-1">
      {[...byDay.entries()].map(([day, daySlots]) => (
        <div key={day}>
          <p className="mb-1 text-xs font-semibold text-zinc-500 uppercase">{day}</p>
          <div className="flex flex-wrap gap-1">
            {daySlots.map((slot) => (
              <Button key={slot.starts_at} variant={selected === slot.starts_at ? "primary" : "secondary"}
                onClick={() => onPick(slot.starts_at)}>
                {formatInGymTime(slot.starts_at, timezone, { timeOnly: true })}
              </Button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export const BOOKING_TONES = {
  pending_confirmation: "amber",
  confirmed: "green",
  completed: "blue",
  cancelled: "neutral",
  no_show: "red",
} as const;
