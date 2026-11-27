"use client";

import {
  ATTENDANCE_METHOD_LABELS,
  ATTENDANCE_STATUS_LABELS,
  describeError,
  formatInGymTime,
  formatVisitDuration,
  hasPermission,
  type AttendanceDetail,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

import { AttendanceHeader } from "@/components/attendance/AttendanceTabs";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { ATTENDANCE_STATUS_TONES, toZonedInputValue, zonedInputToIso } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { linkClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const ACTION_LABELS: Record<string, string> = {
  check_in: "Checked in",
  check_out: "Checked out",
  auto_close: "Closed automatically",
  correct: "Corrected",
  void: "Voided",
};

export function AttendanceRecordView() {
  const { recordId } = useParams<{ recordId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const can = (p: Parameters<typeof hasPermission>[1]) => hasPermission(activeMembership, p);
  const record = useApiData(can("attendance:read") ? `att-record:${gymId}:${recordId}` : null, () =>
    api.attendance.get(gymId, recordId),
  );
  const [notice, setNotice] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!can("attendance:read")) return <Alert tone="warning">Your role does not include attendance.</Alert>;
  if (record.error) return <Alert tone="error">{record.error}</Alert>;
  if (!record.data) return <FullPageSpinner label="Loading visit…" />;
  const r = record.data;
  const done = (text: string) => {
    setNotice(text);
    record.reload();
  };

  return (
    <div className="space-y-6">
      <AttendanceHeader title={`Visit by ${r.member.full_name}`} description={`Times in ${tz}.`} />
      {notice && <Alert tone="success">{notice}</Alert>}
      <Card>
        <dl className="grid gap-4 text-sm sm:grid-cols-3">
          <Item label="Member">
            <Link href={`/dashboard/members/${r.member.id}`} className={linkClass}>{r.member.full_name}</Link>{" "}
            <span className="font-mono text-xs text-zinc-500">{r.member.member_code}</span>
          </Item>
          <Item label="Status"><Badge tone={ATTENDANCE_STATUS_TONES[r.status]}>{ATTENDANCE_STATUS_LABELS[r.status]}</Badge></Item>
          <Item label="Method">{ATTENDANCE_METHOD_LABELS[r.method]}</Item>
          <Item label="Check-in">{formatInGymTime(r.check_in_at, tz)}</Item>
          <Item label="Check-out">
            {r.check_out_at ? formatInGymTime(r.check_out_at, tz) : r.status === "auto_closed" ? "Not recorded (closed automatically)" : "-"}
          </Item>
          <Item label="Duration">{formatVisitDuration(r.duration_seconds)}</Item>
          {r.note && <Item label="Manual check-in reason">{r.note}</Item>}
          {r.correction_reason && <Item label="Last correction">{r.correction_reason}</Item>}
          {r.void_reason && <Item label="Void reason">{r.void_reason}</Item>}
        </dl>
      </Card>

      {r.status === "checked_in" && can("attendance:check_in") && <CheckOutCard gymId={gymId} record={r} onDone={done} />}
      {r.status !== "voided" && can("attendance:manage") && (
        <div className="grid gap-6 lg:grid-cols-2">
          <CorrectCard gymId={gymId} tz={tz} record={r} onDone={done} />
          <VoidCard gymId={gymId} record={r} onDone={done} />
        </div>
      )}

      <Card title="History" description="Every change to this visit, with who made it and why.">
        <ol className="space-y-3 text-sm">
          {r.events.map((e, index) => (
            <li key={`${e.occurred_at}-${index}`} className="border-l-2 border-emerald-500 pl-3">
              <p className="font-medium">{ACTION_LABELS[e.action] ?? e.action}</p>
              <p className="text-xs text-zinc-500">{formatInGymTime(e.occurred_at, tz)}{e.actor_user_id ? "" : " · system"}</p>
              {e.reason && <p>Reason: {e.reason}</p>}
              {e.action === "correct" && (
                <p className="text-xs text-zinc-600 dark:text-zinc-400">
                  Before: in {formatInGymTime(String(e.previous.check_in_at ?? ""), tz)}
                  {e.previous.check_out_at ? `, out ${formatInGymTime(String(e.previous.check_out_at), tz)}` : ""}
                </p>
              )}
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-zinc-500">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}

function CheckOutCard({ gymId, record, onDone }: { gymId: string; record: AttendanceDetail; onDone: (t: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    setBusy(true);
    setError(null);
    try {
      await api.attendance.checkOut(gymId, record.id);
      onDone("Checked out.");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="Check out">
      {error && <Alert tone="error">{error}</Alert>}
      <Button onClick={() => void run()} loading={busy}>Check {record.member.full_name} out now</Button>
    </Card>
  );
}

function CorrectCard({ gymId, tz, record, onDone }: {
  gymId: string;
  tz: string;
  record: AttendanceDetail;
  onDone: (t: string) => void;
}) {
  const [checkIn, setCheckIn] = useState(toZonedInputValue(record.check_in_at, tz));
  const [checkOut, setCheckOut] = useState(record.check_out_at ? toZonedInputValue(record.check_out_at, tz) : "");
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function review(event: FormEvent) {
    event.preventDefault();
    setError(null);
    const inIso = zonedInputToIso(checkIn, tz);
    const outIso = checkOut ? zonedInputToIso(checkOut, tz) : null;
    if (!inIso || (checkOut && !outIso)) return setError("Enter valid dates and times.");
    if (outIso && outIso < inIso) return setError("Check-out must be after check-in.");
    if (reason.trim().length < 3) return setError("A reason is required (at least 3 characters).");
    setConfirming(true);
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.attendance.correct(gymId, record.id, {
        check_in_at: zonedInputToIso(checkIn, tz) ?? undefined,
        check_out_at: checkOut ? zonedInputToIso(checkOut, tz) ?? undefined : undefined,
        reason: reason.trim(),
      });
      setConfirming(false);
      setReason("");
      onDone("Visit corrected. The previous times are kept in the history.");
    } catch (err) {
      setError(describeError(err));
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Correct times" description={`Enter times in the gym's time zone (${tz}).`}>
      <form onSubmit={review} className="space-y-3">
        {error && <Alert tone="error">{error}</Alert>}
        <TextField label="Check-in" name="check_in_at" type="datetime-local" value={checkIn}
          onChange={(e) => { setCheckIn(e.target.value); setConfirming(false); }} />
        <TextField label="Check-out" name="check_out_at" type="datetime-local" value={checkOut}
          hint="Leave empty to keep it open" onChange={(e) => { setCheckOut(e.target.value); setConfirming(false); }} />
        <TextField label="Reason for the correction" name="correction_reason" value={reason} maxLength={300} required
          onChange={(e) => { setReason(e.target.value); setConfirming(false); }} />
        {confirming ? (
          <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950/40">
            <p>Change this visit to {checkIn.replace("T", " ")}{checkOut ? ` – ${checkOut.replace("T", " ")}` : ""}? This is recorded in the audit log.</p>
            <div className="flex gap-2">
              <Button onClick={() => void save()} loading={busy}>Confirm correction</Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>Back</Button>
            </div>
          </div>
        ) : (
          <Button type="submit" variant="secondary">Review correction</Button>
        )}
      </form>
    </Card>
  );
}

function VoidCard({ gymId, record, onDone }: { gymId: string; record: AttendanceDetail; onDone: (t: string) => void }) {
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      await api.attendance.void(gymId, record.id, reason.trim());
      onDone("Visit voided. It is kept for the record but no longer counts.");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  }

  return (
    <Card title="Void visit" description="For visits recorded in error. The record is kept but excluded from history, limits and reports.">
      <div className="space-y-3">
        {error && <Alert tone="error">{error}</Alert>}
        <TextField label="Reason for voiding" name="void_reason" value={reason} maxLength={300} required
          onChange={(e) => { setReason(e.target.value); setConfirming(false); }} />
        {confirming ? (
          <div className="space-y-2 rounded-md border border-red-300 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950/40">
            <p>Void this visit by {record.member.full_name}? This cannot be undone.</p>
            <div className="flex gap-2">
              <Button variant="danger" onClick={() => void run()} loading={busy}>Confirm void</Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>Back</Button>
            </div>
          </div>
        ) : (
          <Button variant="danger" disabled={reason.trim().length < 3} onClick={() => setConfirming(true)}>Void visit…</Button>
        )}
      </div>
    </Card>
  );
}
