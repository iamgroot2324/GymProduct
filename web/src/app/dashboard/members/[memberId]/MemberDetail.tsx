"use client";

import {
  GENDER_LABELS,
  MEMBERSHIP_STATE_LABELS,
  MEMBER_STATUS_LABELS,
  SUBSCRIPTION_STATUS_LABELS,
  describeError,
  formatMoney,
  hasPermission,
  type GymMember,
  type MemberStatus,
  type Subscription,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { MemberAppAccessCard, MemberAttendance } from "@/components/attendance/MemberAttendance";
import { MemberBilling } from "@/components/finance/MemberBilling";
import { MemberForm } from "@/components/members/MemberForm";
import { MemberPhoto } from "@/components/members/MemberPhoto";
import { AssignPlanForm } from "@/components/subscriptions/AssignPlanForm";
import { Alert, Badge, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { MEMBERSHIP_TONES, MEMBER_STATUS_TONES, SUBSCRIPTION_TONES, formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export function MemberDetail() {
  const { memberId } = useParams<{ memberId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const can = (permission: Parameters<typeof hasPermission>[1]) => hasPermission(activeMembership, permission);

  const member = useApiData(`member:${gymId}:${memberId}`, () => api.members.get(gymId, memberId));
  const history = useApiData(can("subscriptions:read") ? `member-subs:${gymId}:${memberId}` : null, () =>
    api.members.subscriptions(gymId, memberId),
  );
  const plans = useApiData(can("subscriptions:create") ? `active-plans:${gymId}` : null, () =>
    api.plans.list(gymId, { is_active: true, limit: 100 }),
  );
  const [editing, setEditing] = useState(false);

  if (!activeMembership) return null;
  if (member.error) {
    return (
      <div className="space-y-4">
        <BackLink />
        <Alert tone="error">{member.error}</Alert>
      </div>
    );
  }
  if (!member.data) return <FullPageSpinner label="Loading member…" />;
  const m = member.data;
  const refresh = () => {
    member.reload();
    history.reload();
  };

  return (
    <div className="space-y-6">
      <BackLink />
      <Card>
        <div className="flex flex-col gap-6 sm:flex-row sm:items-start">
          <MemberPhoto gymId={gymId} memberId={m.id} name={m.full_name} hasPhoto={m.has_photo} version={m.updated_at}
            editable={can("members:update")} onChanged={member.reload} />
          <div className="flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-bold tracking-tight">{m.full_name}</h1>
              <Badge tone={MEMBER_STATUS_TONES[m.status]}>{MEMBER_STATUS_LABELS[m.status]}</Badge>
              <Badge tone={MEMBERSHIP_TONES[m.membership.status]}>
                Membership: {MEMBERSHIP_STATE_LABELS[m.membership.status]}
              </Badge>
            </div>
            <p className="font-mono text-sm text-zinc-500">{m.member_code}</p>
            {m.status !== "active" && m.status_reason && (
              <p className="text-sm text-zinc-600 dark:text-zinc-400">Reason: {m.status_reason}</p>
            )}
            <div className="flex flex-wrap gap-2 pt-2">
              {can("members:update") && !editing && (
                <Button variant="secondary" onClick={() => setEditing(true)}>Edit details</Button>
              )}
              {can("members:manage_status") && (
                <StatusActions gymId={gymId} member={m} onChanged={member.reload} />
              )}
            </div>
          </div>
        </div>
      </Card>

      {editing ? (
        <Card title="Edit member">
          <MemberForm member={m} submitLabel="Save changes" canEditNotes={can("members:notes")}
            onSubmit={async (payload) => {
              await api.members.update(gymId, m.id, payload);
              setEditing(false);
              member.reload();
            }}
            onCancel={() => setEditing(false)} />
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card title="Profile" className="lg:col-span-2">
            <dl className="grid gap-4 text-sm sm:grid-cols-2">
              {m.contact_visible ? (
                <>
                  <Detail label="Email" value={m.email} />
                  <Detail label="Phone" value={m.phone} />
                  <Detail label="Address" value={m.address} />
                </>
              ) : (
                <Detail label="Contact details" value="Hidden for your role" />
              )}
              <Detail label="Date of birth" value={formatDate(m.date_of_birth)} />
              <Detail label="Gender" value={m.gender ? GENDER_LABELS[m.gender] : null} />
              <Detail label="Joined" value={formatDate(m.joined_on)} />
              <Detail label="Emergency contact"
                value={m.emergency_contact_name ? `${m.emergency_contact_name} ${m.emergency_contact_phone ?? ""}` : null} />
            </dl>
            {m.notes && (
              <div className="mt-5 rounded-lg bg-amber-50 p-4 text-sm dark:bg-amber-950/40">
                <p className="font-semibold text-amber-900 dark:text-amber-200">Private notes</p>
                <p className="mt-1 whitespace-pre-wrap text-amber-900 dark:text-amber-100">{m.notes}</p>
              </div>
            )}
          </Card>
          <Card title="Current membership">
            {m.membership.status === "none" ? (
              <p className="text-sm text-zinc-500">No membership plan yet.</p>
            ) : (
              <dl className="space-y-3 text-sm">
                <Detail label="Plan" value={m.membership.plan_name} />
                <Detail label="Status" value={<Badge tone={MEMBERSHIP_TONES[m.membership.status]}>{MEMBERSHIP_STATE_LABELS[m.membership.status]}</Badge>} />
                <Detail label="Period" value={`${formatDate(m.membership.start_date)} – ${formatDate(m.membership.end_date)}`} />
              </dl>
            )}
          </Card>
        </div>
      )}

      {can("subscriptions:create") && m.status === "active" && (
        <Card title="Assign a membership plan" description="Creates an unpaid subscription; payments are recorded separately.">
          {plans.error && <Alert tone="error">{plans.error}</Alert>}
          {plans.data && (
            <AssignPlanForm gymId={gymId} memberId={m.id} plans={plans.data.items} onAssigned={refresh} />
          )}
        </Card>
      )}
      {can("subscriptions:create") && m.status !== "active" && (
        <Alert tone="info">Reactivate this member to assign a plan.</Alert>
      )}

      {can("subscriptions:read") && (
        <Card title="Subscription history">
          {history.error && <Alert tone="error">{history.error}</Alert>}
          {history.data && history.data.length === 0 && <p className="text-sm text-zinc-500">No subscriptions yet.</p>}
          {history.data && history.data.length > 0 && (
            <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {history.data.map((subscription) => (
                <SubscriptionRow key={subscription.id} gymId={gymId} subscription={subscription}
                  canRenew={can("subscriptions:create") && m.status === "active"}
                  canCancel={can("subscriptions:cancel")} onChanged={refresh} />
              ))}
            </ul>
          )}
        </Card>
      )}

      <MemberAttendance gymId={gymId} memberId={m.id} active={m.status === "active"} />
      <MemberBilling gymId={gymId} memberId={m.id} hasEmail={Boolean(m.email)} />
      <MemberAppAccessCard gymId={gymId} memberId={m.id} hasEmail={Boolean(m.email)} />
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/dashboard/members" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">
      ← Members
    </Link>
  );
}

function Detail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt className="text-zinc-500 dark:text-zinc-400">{label}</dt>
      <dd className="mt-0.5 font-medium">{value || "—"}</dd>
    </div>
  );
}

function StatusActions({ gymId, member, onChanged }: { gymId: string; member: GymMember; onChanged: () => void }) {
  const [target, setTarget] = useState<MemberStatus | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options: { status: MemberStatus; label: string; variant: "secondary" | "danger" }[] = [
    { status: "active" as const, label: "Reactivate", variant: "secondary" as const },
    { status: "suspended" as const, label: "Suspend", variant: "danger" as const },
    { status: "inactive" as const, label: "Deactivate", variant: "secondary" as const },
  ].filter((option) => option.status !== member.status);

  async function confirm() {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      await api.members.setStatus(gymId, member.id, target, reason);
      setTarget(null);
      setReason("");
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  if (target) {
    return (
      <div className="flex w-full flex-wrap items-center gap-2">
        <label className="min-w-56 flex-1">
          <span className="sr-only">Reason</span>
          <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={300}
            placeholder={`Reason for "${MEMBER_STATUS_LABELS[target]}" (optional)`}
            className="w-full rounded-md border border-zinc-300 px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
        </label>
        <Button variant={target === "suspended" ? "danger" : "primary"} loading={busy} onClick={() => void confirm()}>
          Confirm
        </Button>
        <Button variant="ghost" onClick={() => setTarget(null)}>Cancel</Button>
        {error && <p role="alert" className="w-full text-sm text-red-600">{error}</p>}
      </div>
    );
  }
  return (
    <>
      {options.map((option) => (
        <Button key={option.status} variant={option.variant} onClick={() => setTarget(option.status)}>
          {option.label}
        </Button>
      ))}
    </>
  );
}

function SubscriptionRow({ gymId, subscription: s, canRenew, canCancel, onChanged }: {
  gymId: string;
  subscription: Subscription;
  canRenew: boolean;
  canCancel: boolean;
  onChanged: () => void;
}) {
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancellable = ["upcoming", "active", "grace"].includes(s.status);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setCancelling(false);
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 py-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-medium">
            {s.plan_name}{" "}
            <Badge tone={SUBSCRIPTION_TONES[s.status]}>{SUBSCRIPTION_STATUS_LABELS[s.status]}</Badge>{" "}
            <Badge tone={s.payment_status === "paid" ? "green" : "amber"}>{s.payment_status.replace("_", " ")}</Badge>
          </p>
          <p className="text-zinc-600 dark:text-zinc-400">
            {formatDate(s.start_date)} – {formatDate(s.end_date)}
            {s.grace_period_days > 0 && ` (grace until ${formatDate(s.grace_end_date)})`}
          </p>
          <p className="text-zinc-600 dark:text-zinc-400">
            {formatMoney(s.final_amount, s.currency)}
            {s.discount_amount !== "0.00" && ` (price ${formatMoney(s.price)} − discount ${formatMoney(s.discount_amount)})`}
            {s.renewed_from_id && " · renewal"}
          </p>
          {s.cancellation_reason && <p className="text-zinc-500">Cancelled: {s.cancellation_reason}</p>}
        </div>
        <div className="flex gap-2">
          {canRenew && s.status !== "cancelled" && (
            <Button variant="secondary" disabled={busy}
              onClick={() => void run(() => api.subscriptions.renew(gymId, s.id))}>
              Renew
            </Button>
          )}
          {canCancel && cancellable && !cancelling && (
            <Button variant="ghost" disabled={busy} onClick={() => setCancelling(true)}>Cancel</Button>
          )}
        </div>
      </div>
      {cancelling && (
        <div className="flex flex-wrap items-center gap-2">
          <label className="min-w-56 flex-1">
            <span className="sr-only">Cancellation reason</span>
            <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500}
              placeholder="Cancellation reason (required)"
              className="w-full rounded-md border border-zinc-300 px-3 py-2 dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <Button variant="danger" loading={busy} disabled={!reason.trim()}
            onClick={() => void run(() => api.subscriptions.cancel(gymId, s.id, reason.trim()))}>
            Cancel subscription
          </Button>
          <Button variant="ghost" onClick={() => setCancelling(false)}>Keep</Button>
        </div>
      )}
      {error && <p role="alert" className="text-red-600">{error}</p>}
    </li>
  );
}
