"use client";

import {
  EMPLOYMENT_STATUS_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
  type EmploymentStatus,
  type GymMember,
  type TrainerInvite,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { MemberPhoto } from "@/components/members/MemberPhoto";
import { InviteResult } from "@/components/trainers/InviteResult";
import { EMPLOYMENT_TONES } from "@/components/trainers/TrainerForm";
import { TrainerStatsPanel } from "@/components/trainers/TrainerStatsPanel";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const linkClass =
  "rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800";

export function TrainerDetail() {
  const { trainerId } = useParams<{ trainerId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const timezone = activeMembership?.gym.timezone ?? "UTC";
  const canManage = hasPermission(activeMembership, "trainers:manage");
  const canSeeHistory = hasPermission(activeMembership, "trainers:read");

  const [showEnded, setShowEnded] = useState(false);
  const dashboard = useApiData(gymId ? `trainer-dash:${trainerId}` : null, () =>
    api.trainers.dashboard(gymId, trainerId),
  );
  const links = useApiData(gymId ? `trainer-links:${trainerId}:${showEnded}` : null, () =>
    api.trainers.members(gymId, trainerId, { include_ended: showEnded, limit: 100 }),
  );
  const history = useApiData(gymId && canSeeHistory ? `trainer-history:${trainerId}` : null, () =>
    api.trainers.statusHistory(gymId, trainerId),
  );

  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [invite, setInvite] = useState<TrainerInvite | null>(null);
  const [statusTarget, setStatusTarget] = useState<EmploymentStatus | null>(null);
  const [reason, setReason] = useState("");
  const [ending, setEnding] = useState<{ id: string; name: string } | null>(null);
  const [endReason, setEndReason] = useState("");

  function reloadAll() {
    dashboard.reload();
    links.reload();
    history.reload();
  }

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      reloadAll();
      return true;
    } catch (err) {
      setActionError(describeError(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!activeMembership) return null;
  if (dashboard.loading && !dashboard.data) return <FullPageSpinner label="Loading trainer…" />;
  if (dashboard.error || !dashboard.data) return <Alert tone="error">{dashboard.error ?? "Trainer not found."}</Alert>;
  const trainer = dashboard.data.trainer;
  const isSelf = trainer.account.state === "linked" && activeMembership.role === "trainer";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-4">
        <MemberPhoto kind="trainer" gymId={gymId} memberId={trainer.id} name={trainer.full_name}
          hasPhoto={trainer.has_photo} version={trainer.updated_at} editable={canManage} onChanged={reloadAll} />
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-bold tracking-tight">{trainer.full_name}</h1>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            {trainer.email}{trainer.phone ? ` · ${trainer.phone}` : ""}
          </p>
          <div className="mt-1 flex flex-wrap gap-2">
            <Badge tone={EMPLOYMENT_TONES[trainer.employment_status]}>{EMPLOYMENT_STATUS_LABELS[trainer.employment_status]}</Badge>
            <Badge tone={trainer.account.state === "linked" ? "blue" : "neutral"}>
              {trainer.account.state === "linked" ? "Login linked" : trainer.account.state === "invited" ? "Invitation pending" : "No login"}
            </Badge>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {(canManage || isSelf) && (
            <Link href={`/dashboard/trainers/${trainer.id}/availability`} className={linkClass}>Availability</Link>
          )}
          {canManage && <Link href={`/dashboard/trainers/${trainer.id}/edit`} className={linkClass}>Edit profile</Link>}
        </div>
      </div>

      {notice && <Alert tone="success">{notice}</Alert>}
      {actionError && <Alert tone="error">{actionError}</Alert>}
      {invite && <InviteResult invite={invite} />}

      <TrainerStatsPanel dashboard={dashboard.data} timezone={timezone} />

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Profile">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
            <dt className="text-zinc-500">Specializations</dt><dd>{trainer.specializations.join(", ") || "—"}</dd>
            <dt className="text-zinc-500">Experience</dt>
            <dd>{trainer.experience_years != null ? `${trainer.experience_years} years` : "—"}</dd>
            <dt className="text-zinc-500">Joined</dt><dd>{formatDate(trainer.joining_date)}</dd>
            <dt className="text-zinc-500">Biography</dt><dd className="whitespace-pre-line">{trainer.bio ?? "—"}</dd>
            <dt className="text-zinc-500">Qualifications</dt>
            <dd>
              {trainer.qualifications.length === 0 ? "—" : (
                <ul className="list-disc pl-4">
                  {trainer.qualifications.map((q, i) => (
                    <li key={i}>{q.name}{q.issuer ? `, ${q.issuer}` : ""}{q.year ? ` (${q.year})` : ""}</li>
                  ))}
                </ul>
              )}
            </dd>
          </dl>
        </Card>

        {canManage && (
          <Card title="Account and status">
            <div className="space-y-4 text-sm">
              {trainer.account.state !== "linked" && trainer.employment_status === "active" && (
                <div>
                  <p className="mb-2 text-zinc-600 dark:text-zinc-400">
                    {trainer.account.state === "invited"
                      ? `Invitation pending until ${formatInGymTime(trainer.account.invitation_expires_at, timezone)}. Revoke it on the Staff page to send a new one.`
                      : "The trainer has no login yet. Invite them to sign in with their email."}
                  </p>
                  {trainer.account.state === "not_linked" && (
                    <Button loading={busy} onClick={() => run(async () => setInvite(await api.trainers.invite(gymId, trainer.id)), "Invitation created.")}>
                      Send invitation
                    </Button>
                  )}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                {(["active", "suspended", "inactive"] as const)
                  .filter((s) => s !== trainer.employment_status)
                  .map((s) => (
                    <Button key={s} variant={s === "active" ? "secondary" : "danger"} onClick={() => { setStatusTarget(s); setReason(""); }}>
                      {s === "active" ? "Reactivate" : s === "suspended" ? "Suspend" : "Deactivate"}
                    </Button>
                  ))}
              </div>
              {statusTarget && (
                <form className="space-y-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-700"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run(() => api.trainers.changeStatus(gymId, trainer.id, statusTarget, reason), "Status updated.")
                      .then((ok) => ok && setStatusTarget(null));
                  }}>
                  <p>
                    Change status to <strong>{EMPLOYMENT_STATUS_LABELS[statusTarget]}</strong>.
                    {statusTarget !== "active" && " The trainer's login is suspended."}
                    {statusTarget === "inactive" && " All member assignments are ended."}
                  </p>
                  <TextField label={statusTarget === "active" ? "Reason (optional)" : "Reason"} name="status_reason" value={reason}
                    required={statusTarget !== "active"} minLength={3} maxLength={300}
                    onChange={(e) => setReason(e.target.value)} />
                  <div className="flex gap-2">
                    <Button type="submit" loading={busy}>Confirm</Button>
                    <Button variant="ghost" onClick={() => setStatusTarget(null)}>Cancel</Button>
                  </div>
                </form>
              )}
            </div>
          </Card>
        )}
      </div>

      <Card title="Assigned members" actions={
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} />
          Show history
        </label>
      }>
        {canManage && trainer.employment_status === "active" && (
          <AssignMember gymId={gymId} onAssign={(memberId) =>
            run(() => api.trainers.linkMember(gymId, trainer.id, memberId), "Member assigned.")} />
        )}
        {links.error && <Alert tone="error">{links.error}</Alert>}
        {links.loading && !links.data ? (
          <FullPageSpinner label="Loading members…" />
        ) : links.data && links.data.items.length === 0 ? (
          <p className="py-4 text-sm text-zinc-500">No members assigned.</p>
        ) : (
          <ul className="mt-3 divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {links.data?.items.map((link) => (
              <li key={link.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  {link.member.full_name} <span className="font-mono text-xs text-zinc-500">{link.member.member_code}</span>
                  <span className="block text-xs text-zinc-500">
                    {formatDate(link.started_at)} – {link.ended_at ? `${formatDate(link.ended_at)} (${link.end_reason})` : "now"}
                  </span>
                </span>
                {canManage && link.status === "active" && ending?.id !== link.id && (
                  <Button variant="ghost" onClick={() => { setEnding({ id: link.id, name: link.member.full_name }); setEndReason(""); }}>
                    End assignment
                  </Button>
                )}
                {ending?.id === link.id && (
                  <form className="flex w-full flex-wrap items-end gap-2" onSubmit={(e) => {
                    e.preventDefault();
                    void run(() => api.trainers.endLink(gymId, trainer.id, link.id, endReason.trim()), "Assignment ended.")
                      .then((ok) => ok && setEnding(null));
                  }}>
                    <div className="min-w-56 flex-1">
                      <TextField label={`Why is ${ending.name} no longer assigned?`} name="end_reason" required minLength={3}
                        maxLength={300} value={endReason} onChange={(e) => setEndReason(e.target.value)} />
                    </div>
                    <Button type="submit" variant="danger" loading={busy} disabled={endReason.trim().length < 3}>End assignment</Button>
                    <Button variant="ghost" onClick={() => setEnding(null)}>Cancel</Button>
                  </form>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      {canSeeHistory && (
        <Card title="Status history">
          {history.error && <Alert tone="error">{history.error}</Alert>}
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {history.data?.map((event) => (
              <li key={event.id} className="py-2">
                <span className="font-medium">
                  {event.from_status ? `${EMPLOYMENT_STATUS_LABELS[event.from_status]} → ` : ""}{EMPLOYMENT_STATUS_LABELS[event.to_status]}
                </span>
                {event.reason && <span className="text-zinc-600 dark:text-zinc-400"> · {event.reason}</span>}
                <span className="block text-xs text-zinc-500">
                  {formatInGymTime(event.occurred_at, timezone)}{event.actor_name ? ` by ${event.actor_name}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

/** Search the gym's members and assign one to the trainer. */
function AssignMember({ gymId, onAssign }: { gymId: string; onAssign: (memberId: string) => Promise<unknown> }) {
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<GymMember[]>([]);

  useEffect(() => {
    const term = search.trim();
    if (term.length < 2) return;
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

  const visible = search.trim().length >= 2 ? results : [];
  return (
    <div className="mb-2">
      <label className="block text-sm">
        <span className="mb-1 block font-medium">Assign a member</span>
        <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search active members…"
          className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
      </label>
      {visible.length > 0 && (
        <ul className="mt-1 divide-y divide-zinc-100 rounded-md border border-zinc-200 text-sm dark:divide-zinc-800 dark:border-zinc-700">
          {visible.map((m) => (
            <li key={m.id} className="flex items-center justify-between px-3 py-1.5">
              <span>{m.full_name} <span className="font-mono text-xs text-zinc-500">{m.member_code}</span></span>
              <Button variant="secondary" onClick={() => { void onAssign(m.id).then(() => setSearch("")); }}>Assign</Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
