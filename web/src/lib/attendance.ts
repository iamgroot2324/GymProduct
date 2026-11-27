import type { AttendanceStatus } from "@gymnexus/api-client";

type Tone = "neutral" | "green" | "amber" | "red" | "blue";

export const ATTENDANCE_STATUS_TONES: Record<AttendanceStatus, Tone> = {
  checked_in: "green",
  checked_out: "blue",
  auto_closed: "amber",
  voided: "neutral",
};

const pad = (n: number) => String(n).padStart(2, "0");

function zoneParts(instant: Date, timeZone: string): Record<string, number> {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(instant);
  const out: Record<string, number> = {};
  for (const part of parts) if (part.type !== "literal") out[part.type] = Number(part.value);
  return out;
}

/** UTC instant -> "YYYY-MM-DDTHH:mm" wall time in `timeZone` (for <input type="datetime-local">). */
export function toZonedInputValue(iso: string, timeZone: string): string {
  const p = zoneParts(new Date(iso), timeZone);
  return `${p.year}-${pad(p.month ?? 1)}-${pad(p.day ?? 1)}T${pad(p.hour ?? 0)}:${pad(p.minute ?? 0)}`;
}

/**
 * "YYYY-MM-DDTHH:mm" wall time in `timeZone` -> UTC ISO string, independent of the browser's
 * own time zone. Returns null for an invalid value.
 */
export function zonedInputToIso(value: string, timeZone: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const [, y, mo, d, h, mi] = match.map(Number) as [number, number, number, number, number, number];
  const wall = Date.UTC(y, mo - 1, d, h, mi);
  let guess = wall;
  for (let i = 0; i < 2; i += 1) {
    const p = zoneParts(new Date(guess), timeZone);
    const shown = Date.UTC(p.year ?? y, (p.month ?? mo) - 1, p.day ?? d, p.hour ?? h, p.minute ?? mi, p.second ?? 0);
    guess += wall - shown;
  }
  return new Date(guess).toISOString();
}

/** Today's date (YYYY-MM-DD) in the gym's time zone. */
export function gymToday(timeZone: string, now: Date = new Date()): string {
  const p = zoneParts(now, timeZone);
  return `${p.year}-${pad(p.month ?? 1)}-${pad(p.day ?? 1)}`;
}

export function shiftDate(isoDate: string, days: number): string {
  const [y, m, d] = isoDate.split("-").map(Number) as [number, number, number];
  const date = new Date(Date.UTC(y, m - 1, d + days));
  return date.toISOString().slice(0, 10);
}

export const WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

export function formatHour(hour: number): string {
  return `${pad(hour)}:00`;
}
