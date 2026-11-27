"use client";

import {
  CHECK_IN_ERROR_MESSAGES,
  describeError,
  hasPermission,
  isApiError,
  refusedMember,
  type CheckInResult,
  type Eligibility,
  type GymMember,
  type RefusedMember,
} from "@gymnexus/api-client";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { AttendanceHeader } from "@/components/attendance/AttendanceTabs";
import { QrScanner } from "@/components/attendance/QrScanner";
import { Alert, Badge, Button, Card, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";

type Outcome =
  | { kind: "ok"; result: CheckInResult }
  | { kind: "refused"; code: string; message: string; member: RefusedMember | null }
  | { kind: "checked_out"; name: string };

// Codes are single use: once a code has been submitted, seeing it again in the camera is
// ignored (it would only fail as "already used" and hide the real result).
const SEEN_TTL_MS = 120_000;

function refusal(error: unknown): Outcome {
  if (isApiError(error)) {
    return {
      kind: "refused",
      code: error.code,
      message: CHECK_IN_ERROR_MESSAGES[error.code] ?? error.message,
      member: refusedMember(error),
    };
  }
  return { kind: "refused", code: "error", message: describeError(error), member: null };
}

export default function ScanPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canCheckIn = hasPermission(activeMembership, "attendance:check_in");
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const busyRef = useRef(false);
  const seenRef = useRef<Map<string, number>>(new Map());

  const submitCode = useCallback(
    async (text: string, fromCamera: boolean) => {
      const now = Date.now();
      for (const [code, at] of seenRef.current) if (now - at > SEEN_TTL_MS) seenRef.current.delete(code);
      // One request at a time; a camera never resubmits a code it already sent.
      if (busyRef.current || (fromCamera && seenRef.current.has(text))) return;
      seenRef.current.set(text, now);
      busyRef.current = true;
      setBusy(true);
      try {
        const result = await api.attendance.scan(gymId, text);
        setOutcome({ kind: "ok", result });
      } catch (error) {
        setOutcome(refusal(error));
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [gymId],
  );

  if (!activeMembership) return null;
  if (!canCheckIn) return <Alert tone="warning">Your role cannot check members in.</Alert>;

  async function checkOut(recordId: string, name: string) {
    setBusy(true);
    try {
      await api.attendance.checkOut(gymId, recordId);
      setOutcome({ kind: "checked_out", name });
    } catch (error) {
      setOutcome(refusal(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <AttendanceHeader title="Scan & check in"
        description="Scan the member's code from the GymNexus app. Codes change every 45 seconds and work once." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Camera scanner">
          <QrScanner onCode={(text) => void submitCode(text, true)} paused={busy} />
        </Card>
        <Card title="Result">
          <ResultPanel gymId={gymId} outcome={outcome} busy={busy} onCheckOut={checkOut} />
        </Card>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <CodeEntry busy={busy} onSubmit={(text) => void submitCode(text, false)} />
        <ManualCheckIn gymId={gymId} onDone={setOutcome} />
      </div>
    </div>
  );
}

function ResultPanel({ gymId, outcome, busy, onCheckOut }: {
  gymId: string;
  outcome: Outcome | null;
  busy: boolean;
  onCheckOut: (recordId: string, name: string) => void;
}) {
  if (busy) return <p className="text-sm text-zinc-500" aria-live="polite">Checking…</p>;
  if (!outcome) return <p className="text-sm text-zinc-500">Waiting for a code.</p>;
  if (outcome.kind === "checked_out") {
    return <div aria-live="polite"><Alert tone="success">{outcome.name} checked out.</Alert></div>;
  }
  if (outcome.kind === "ok") {
    const { member, message } = outcome.result;
    return (
      <div className="space-y-4" aria-live="polite">
        <Alert tone="success">{message}</Alert>
        <div className="flex items-start gap-4">
          <MemberPhoto gymId={gymId} memberId={member.id} hasPhoto={member.has_photo} />
          <dl className="space-y-1 text-sm">
            <p className="text-lg font-semibold">{member.full_name}</p>
            <p className="font-mono text-xs text-zinc-500">{member.member_code}</p>
            <p>
              {member.plan_name} · valid until {formatDate(member.valid_until)}{" "}
              {member.membership_status === "grace" && <Badge tone="amber">Grace period</Badge>}
            </p>
            {member.visits_allowed !== null && (
              <p>Visits: {member.visits_used} of {member.visits_allowed}</p>
            )}
            {member.access_restrictions && (
              <p className="text-amber-700 dark:text-amber-400">Access: {member.access_restrictions}</p>
            )}
          </dl>
        </div>
      </div>
    );
  }
  const { member } = outcome;
  return (
    <div className="space-y-3" aria-live="assertive">
      <Alert tone={outcome.code === "already_checked_in" ? "warning" : "error"}>{outcome.message}</Alert>
      {member && (
        <p className="text-sm">
          <span className="font-semibold">{member.full_name}</span>{" "}
          <span className="font-mono text-xs text-zinc-500">{member.member_code}</span>
          {member.plan_name && <> · {member.plan_name}</>}
          {member.valid_until && <> · until {formatDate(member.valid_until)}</>}
        </p>
      )}
      {outcome.code === "already_checked_in" && member?.open_record_id && (
        <Button variant="secondary" onClick={() => onCheckOut(member.open_record_id ?? "", member.full_name)}>
          Check {member.full_name} out
        </Button>
      )}
    </div>
  );
}

function MemberPhoto({ gymId, memberId, hasPhoto }: { gymId: string; memberId: string; hasPhoto: boolean }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!hasPhoto) return;
    let objectUrl: string | null = null;
    let active = true;
    api.members.photo(gymId, memberId).then(
      (blob) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      },
      () => undefined,
    );
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [gymId, memberId, hasPhoto]);
  if (!hasPhoto || !url) {
    return <div aria-hidden="true" className="grid h-20 w-20 shrink-0 place-items-center rounded-lg bg-zinc-100 text-2xl dark:bg-zinc-800">👤</div>;
  }
  // eslint-disable-next-line @next/next/no-img-element -- authenticated blob URL
  return <img src={url} alt="Member photo" className="h-20 w-20 shrink-0 rounded-lg object-cover" />;
}

function CodeEntry({ busy, onSubmit }: { busy: boolean; onSubmit: (text: string) => void }) {
  const [text, setText] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    onSubmit(text.trim());
    setText("");
  }
  return (
    <Card title="Type or paste a code" description="For handheld barcode scanners that type the code, or when the camera is unavailable.">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1">
          <TextField label="Check-in code" name="payload" value={text} autoComplete="off" spellCheck={false}
            maxLength={200} onChange={(e) => setText(e.target.value)} placeholder="gnx1.…" />
        </div>
        <Button type="submit" disabled={busy || !text.trim()}>Check in</Button>
      </form>
    </Card>
  );
}

function ManualCheckIn({ gymId, onDone }: { gymId: string; onDone: (outcome: Outcome) => void }) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<GymMember[] | null>(null);
  const [selected, setSelected] = useState<GymMember | null>(null);
  const [eligibility, setEligibility] = useState<Eligibility | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function search(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSelected(null);
    if (q.trim().length < 2) return setError("Type at least 2 characters of a name or member code.");
    try {
      setResults((await api.members.list(gymId, { q: q.trim(), limit: 8 })).items);
    } catch (err) {
      setError(describeError(err));
    }
  }

  async function choose(member: GymMember) {
    setSelected(member);
    setEligibility(null);
    setError(null);
    try {
      setEligibility(await api.attendance.memberEligibility(gymId, member.id));
    } catch (err) {
      setError(describeError(err));
    }
  }

  async function checkIn(event: FormEvent) {
    event.preventDefault();
    if (!selected) return;
    if (reason.trim().length < 3) return setError("Give a reason (at least 3 characters), e.g. “Phone not available”.");
    setBusy(true);
    setError(null);
    try {
      onDone({ kind: "ok", result: await api.attendance.manualCheckIn(gymId, selected.id, reason.trim()) });
      setSelected(null);
      setResults(null);
      setReason("");
      setQ("");
    } catch (err) {
      onDone(refusal(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Manual check-in" description="When the member cannot show their code. The same membership rules apply and the reason is recorded.">
      <div className="space-y-4">
        {error && <Alert tone="error">{error}</Alert>}
        <form onSubmit={search} className="flex flex-wrap items-end gap-2">
          <div className="min-w-0 flex-1">
            <TextField label="Find member (name or code)" name="member_search" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <Button type="submit" variant="secondary">Search</Button>
        </form>
        {results && results.length === 0 && <p className="text-sm text-zinc-500">No members found.</p>}
        {results && results.length > 0 && !selected && (
          <ul className="divide-y divide-zinc-100 rounded-md border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
            {results.map((m) => (
              <li key={m.id}>
                <button type="button" onClick={() => void choose(m)}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800">
                  <span>{m.full_name} <span className="font-mono text-xs text-zinc-500">{m.member_code}</span></span>
                  <span className="text-xs text-zinc-500">{m.status}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {selected && (
          <form onSubmit={checkIn} className="space-y-3">
            <p className="text-sm">
              <span className="font-semibold">{selected.full_name}</span>{" "}
              <span className="font-mono text-xs text-zinc-500">{selected.member_code}</span>
            </p>
            {eligibility && (
              <Alert tone={eligibility.allowed ? "success" : "warning"}>
                {eligibility.message}
                {eligibility.plan_name && ` (${eligibility.plan_name}${eligibility.end_date ? `, until ${formatDate(eligibility.end_date)}` : ""})`}
              </Alert>
            )}
            <TextField label="Reason" name="reason" value={reason} maxLength={300} required
              hint="Required for manual check-ins" onChange={(e) => setReason(e.target.value)} />
            <div className="flex gap-2">
              <Button type="submit" loading={busy}>Check in manually</Button>
              <Button variant="ghost" onClick={() => setSelected(null)}>Cancel</Button>
            </div>
          </form>
        )}
      </div>
    </Card>
  );
}
