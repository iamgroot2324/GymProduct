"use client";

import {
  ATTENDANCE_STATUS_LABELS,
  CHECK_IN_ERROR_MESSAGES,
  describeError,
  formatInGymTime,
  formatVisitDuration,
  hasPermission,
  isApiError,
  type MemberAppInvite,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { VisitBars } from "@/components/attendance/AttendanceTabs";
import { Alert, Badge, Button, Card, StatCard, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { ATTENDANCE_STATUS_TONES } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

/** Attendance profile on a member's page: totals, trend, recent visits, manual check-in/out. */
export function MemberAttendance({ gymId, memberId, active }: { gymId: string; memberId: string; active: boolean }) {
  const { activeMembership } = useAuth();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "attendance:read");
  const canCheckIn = hasPermission(activeMembership, "attendance:check_in");
  const summary = useApiData(canRead ? `member-att-summary:${gymId}:${memberId}` : null, () =>
    api.attendance.memberSummary(gymId, memberId),
  );
  const recent = useApiData(canRead ? `member-att-recent:${gymId}:${memberId}` : null, () =>
    api.attendance.list(gymId, { member_id: memberId, limit: 8 }),
  );
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<{ tone: "success" | "error" | "warning"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  if (!canRead) return null;
  const open = recent.data?.items.find((r) => r.status === "checked_in");
  const reload = () => {
    summary.reload();
    recent.reload();
  };

  async function checkIn(event: FormEvent) {
    event.preventDefault();
    if (reason.trim().length < 3) return setMessage({ tone: "error", text: "A reason is required for a manual check-in." });
    setBusy(true);
    try {
      await api.attendance.manualCheckIn(gymId, memberId, reason.trim());
      setMessage({ tone: "success", text: "Checked in." });
      setReason("");
      reload();
    } catch (err) {
      const text = isApiError(err) ? CHECK_IN_ERROR_MESSAGES[err.code] ?? err.message : describeError(err);
      setMessage({ tone: "warning", text });
    } finally {
      setBusy(false);
    }
  }

  async function checkOut(recordId: string) {
    setBusy(true);
    try {
      await api.attendance.checkOut(gymId, recordId);
      setMessage({ tone: "success", text: "Checked out." });
      reload();
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
    } finally {
      setBusy(false);
    }
  }

  const s = summary.data;
  return (
    <Card title="Attendance">
      <div className="space-y-5">
        {(summary.error || recent.error) && <Alert tone="error">{summary.error ?? recent.error}</Alert>}
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        <div className="grid gap-3 sm:grid-cols-4">
          <StatCard label="Total visits" value={s?.total_visits} />
          <StatCard label="Last 30 days" value={s?.visits_last_30_days} />
          <StatCard label="Last visit" value={s ? (s.last_visit_at ? formatInGymTime(s.last_visit_at, tz, { dateOnly: true }) : "Never") : undefined} />
          <StatCard label="Average stay" value={s ? (s.average_duration_minutes !== null ? `${s.average_duration_minutes} min` : "-") : undefined} />
        </div>
        {s && (
          <VisitBars label="Visits per week, last 12 weeks" height="h-24"
            points={s.weekly.map((w) => ({ key: w.week_start, label: formatDate(w.week_start), value: w.visits }))} />
        )}
        {canCheckIn && (open ? (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Badge tone="green">In the gym since {formatInGymTime(open.check_in_at, tz, { timeOnly: true })}</Badge>
            <Button variant="secondary" loading={busy} onClick={() => void checkOut(open.id)}>Check out</Button>
          </div>
        ) : active && (
          <form onSubmit={checkIn} className="flex flex-wrap items-end gap-2">
            <div className="min-w-0 flex-1">
              <TextField label="Manual check-in reason" name="manual_reason" value={reason} maxLength={300}
                placeholder="e.g. Phone not available" onChange={(e) => setReason(e.target.value)} />
            </div>
            <Button type="submit" loading={busy}>Check in manually</Button>
          </form>
        ))}
        {recent.data && recent.data.items.length > 0 && (
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {recent.data.items.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <Link href={`/dashboard/attendance/${r.id}`} className={linkClass}>{formatInGymTime(r.check_in_at, tz)}</Link>
                <span className="text-zinc-500">{formatVisitDuration(r.duration_seconds)}</span>
                <Badge tone={ATTENDANCE_STATUS_TONES[r.status]}>{ATTENDANCE_STATUS_LABELS[r.status]}</Badge>
              </li>
            ))}
          </ul>
        )}
        {recent.data && recent.data.items.length === 0 && <p className="text-sm text-zinc-500">No visits yet.</p>}
      </div>
    </Card>
  );
}

/** Member-app access: invite the member by email, show the link once, or revoke access. */
export function MemberAppAccessCard({ gymId, memberId, hasEmail }: { gymId: string; memberId: string; hasEmail: boolean }) {
  const { activeMembership } = useAuth();
  const canEdit = hasPermission(activeMembership, "members:update");
  const canRead = hasPermission(activeMembership, "members:read");
  const access = useApiData(canRead ? `member-app:${gymId}:${memberId}` : null, () => api.memberApp.access(gymId, memberId));
  const [invite, setInvite] = useState<MemberAppInvite | null>(null);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!canRead || !access.data) return access.error ? <Alert tone="error">{access.error}</Alert> : null;
  const a = access.data;

  async function sendInvite() {
    setBusy(true);
    setError(null);
    try {
      setInvite(await api.memberApp.invite(gymId, memberId));
      access.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function revoke() {
    setBusy(true);
    setError(null);
    try {
      await api.memberApp.revoke(gymId, memberId);
      setConfirmRevoke(false);
      setInvite(null);
      access.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Member app" description="Lets the member sign in to the GymNexus app to show their check-in QR code and see their visits.">
      <div className="space-y-3 text-sm">
        {error && <Alert tone="error">{error}</Alert>}
        {a.has_login ? (
          <p><Badge tone="green">Active</Badge> Signed in as {a.login_email}</p>
        ) : a.invitation_pending ? (
          <p><Badge tone="amber">Invitation pending</Badge> expires {formatDate(a.invitation_expires_at?.slice(0, 10) ?? null)}</p>
        ) : (
          <p><Badge>No app access</Badge></p>
        )}
        {invite && (
          <Alert tone="info">
            Invitation {invite.email_delivery === "queued" ? `emailed to ${invite.email}` : `created for ${invite.email} (email is not configured)`}.
            Share this link with the member - it is shown only once:{" "}
            <span className="break-all font-mono text-xs">{invite.invite_url}</span>
          </Alert>
        )}
        {canEdit && !a.has_login && (
          hasEmail ? (
            <Button variant="secondary" loading={busy} onClick={() => void sendInvite()}>
              {a.invitation_pending ? "Send a new invitation" : "Invite to member app"}
            </Button>
          ) : (
            <p className="text-zinc-500">Add an email address to this member to invite them.</p>
          )
        )}
        {canEdit && (a.has_login || a.invitation_pending) && (
          confirmRevoke ? (
            <div className="flex flex-wrap items-center gap-2">
              <span>Remove app access for this member?</span>
              <Button variant="danger" loading={busy} onClick={() => void revoke()}>Remove access</Button>
              <Button variant="ghost" onClick={() => setConfirmRevoke(false)}>Back</Button>
            </div>
          ) : (
            <Button variant="ghost" onClick={() => setConfirmRevoke(true)}>Remove app access…</Button>
          )
        )}
      </div>
    </Card>
  );
}

/** Dashboard home for member-app logins: their eligibility and visits. */
export function MemberSelfPanel({ gymId }: { gymId: string }) {
  const { activeMembership } = useAuth();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const eligibility = useApiData(`me-elig:${gymId}`, () => api.me.eligibility(gymId));
  const summary = useApiData(`me-summary:${gymId}`, () => api.me.attendanceSummary(gymId));
  const visits = useApiData(`me-visits:${gymId}`, () => api.me.attendance(gymId, { limit: 10 }));
  const e = eligibility.data;
  return (
    <div className="space-y-6">
      <Alert tone="info">
        Open the GymNexus mobile app and sign in with this account to show your check-in QR code at the front desk.
      </Alert>
      {(eligibility.error || summary.error || visits.error) && (
        <Alert tone="error">{eligibility.error ?? summary.error ?? visits.error}</Alert>
      )}
      {e && (
        <Card title="Your membership">
          <Alert tone={e.allowed ? "success" : "warning"}>{e.message}</Alert>
          {e.plan_name && (
            <p className="mt-3 text-sm">
              {e.plan_name}{e.end_date ? `, valid until ${formatDate(e.end_date)}` : ""}
              {e.visits_allowed !== null ? ` · ${e.visits_used ?? 0} of ${e.visits_allowed} visits used` : ""}
            </p>
          )}
        </Card>
      )}
      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Total visits" value={summary.data?.total_visits} />
        <StatCard label="Last 30 days" value={summary.data?.visits_last_30_days} />
        <StatCard label="Last visit" value={summary.data ? (summary.data.last_visit_at ? formatInGymTime(summary.data.last_visit_at, tz, { dateOnly: true }) : "Never") : undefined} />
      </div>
      <Card title="Recent visits">
        {visits.data && visits.data.items.length === 0 && <p className="text-sm text-zinc-500">No visits yet.</p>}
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {visits.data?.items.map((r) => (
            <li key={r.id} className="flex justify-between py-2">
              <span>{formatInGymTime(r.check_in_at, tz)}</span>
              <span className="text-zinc-500">{formatVisitDuration(r.duration_seconds)}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
