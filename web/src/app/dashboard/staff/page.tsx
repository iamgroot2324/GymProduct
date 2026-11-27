"use client";

import {
  MANAGEABLE_ROLES,
  ROLE_LABELS,
  canManageRole,
  describeError,
  hasPermission,
  isApiError,
  validateEmail,
  type InvitationCreated,
  type StaffAssignableRole,
  type StaffMember,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export default function StaffPage() {
  const { me, activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "staff:read");
  const canInvite = hasPermission(activeMembership, "staff:invite");
  const staff = useApiData(canRead ? `staff:${gymId}` : null, () => api.staff.list(gymId, { limit: 100 }));
  const invitations = useApiData(canInvite ? `invitations:${gymId}` : null, () =>
    api.invitations.list(gymId, { status: "pending", limit: 100 }),
  );

  if (!activeMembership || !me) return null;
  if (!canRead) {
    return <Alert tone="warning">Your role does not include access to the team list.</Alert>;
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Team</h1>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
          Staff accounts for {activeMembership.gym.name}. Access is granted per gym and per role.
        </p>
      </div>

      {canInvite && (
        <InviteForm gymId={gymId} roles={MANAGEABLE_ROLES[activeMembership.role]} onInvited={invitations.reload} />
      )}

      <Card title="Staff" description={staff.data ? `${staff.data.total} member(s)` : undefined}>
        {staff.error && <Alert tone="error">{staff.error}</Alert>}
        {staff.loading && !staff.data ? (
          <FullPageSpinner label="Loading team…" />
        ) : (
          <div className="-mx-6 overflow-x-auto">
            <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
              <thead>
                <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                  <th scope="col" className="px-6 py-2">Name</th>
                  <th scope="col" className="px-6 py-2">Role</th>
                  <th scope="col" className="px-6 py-2">Status</th>
                  <th scope="col" className="px-6 py-2">Joined</th>
                  <th scope="col" className="px-6 py-2"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {staff.data?.items.map((member) => (
                  <StaffRow
                    key={member.id}
                    gymId={gymId}
                    member={member}
                    isSelf={member.user.id === me.user.id}
                    canManage={
                      hasPermission(activeMembership, "staff:manage") &&
                      canManageRole(activeMembership.role, member.role)
                    }
                    assignableRoles={MANAGEABLE_ROLES[activeMembership.role]}
                    onChanged={staff.reload}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {canInvite && (
        <Card title="Pending invitations">
          {invitations.error && <Alert tone="error">{invitations.error}</Alert>}
          {invitations.data && invitations.data.items.length === 0 && (
            <p className="text-sm text-zinc-500">No pending invitations.</p>
          )}
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {invitations.data?.items.map((invitation) => (
              <li key={invitation.id} className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
                <div>
                  <p className="font-medium">{invitation.email}</p>
                  <p className="text-zinc-500">
                    {ROLE_LABELS[invitation.role]} · expires {new Date(invitation.expires_at).toLocaleString()}
                  </p>
                </div>
                {canManageRole(activeMembership.role, invitation.role) && (
                  <RevokeButton gymId={gymId} invitationId={invitation.id} onRevoked={invitations.reload} />
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function InviteForm({ gymId, roles, onInvited }: {
  gymId: string;
  roles: readonly StaffAssignableRole[];
  onInvited: () => void;
}) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<StaffAssignableRole>(roles[roles.length - 1] ?? "trainer");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<InvitationCreated | null>(null);
  const [copied, setCopied] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const emailError = validateEmail(email);
    setFieldErrors(emailError ? { email: emailError } : {});
    setError(null);
    setCreated(null);
    setCopied(false);
    if (emailError) return;
    setSubmitting(true);
    try {
      const result = await api.invitations.create(gymId, { email: email.trim(), role });
      setCreated(result);
      setEmail("");
      onInvited();
    } catch (err) {
      if (isApiError(err) && err.status === 422) setFieldErrors(err.fieldErrors());
      else setError(describeError(err));
    } finally {
      setSubmitting(false);
    }
  }

  async function copyLink() {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.invite_url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <Card title="Invite a staff member" description="They will join this gym with the role you choose.">
      <form onSubmit={handleSubmit} noValidate className="grid items-start gap-4 sm:grid-cols-[1fr_12rem_auto]">
        <TextField
          label="Email"
          name="email"
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={fieldErrors.email}
        />
        <SelectField
          label="Role"
          name="role"
          value={role}
          onChange={(event) => setRole(event.target.value as StaffAssignableRole)}
          error={fieldErrors.role}
          options={roles.map((value) => ({ value, label: ROLE_LABELS[value] }))}
        />
        <Button type="submit" loading={submitting} className="sm:mt-6">
          Send invite
        </Button>
      </form>
      {error && (
        <div className="mt-4">
          <Alert tone="error">{error}</Alert>
        </div>
      )}
      {created && (
        <div className="mt-4 space-y-3">
          <Alert tone="success">
            Invitation created for <strong>{created.invitation.email}</strong>.{" "}
            {created.email_delivery === "queued"
              ? "An email with the link is on its way."
              : "Email delivery is not configured, so share this link with them directly."}{" "}
            The link is shown only once.
          </Alert>
          <div className="flex flex-wrap items-center gap-2">
            <input
              readOnly
              value={created.invite_url}
              aria-label="Invitation link"
              className="min-w-0 flex-1 rounded-md border border-zinc-300 bg-zinc-50 px-3 py-2 font-mono text-xs dark:border-zinc-700 dark:bg-zinc-950"
              onFocus={(event) => event.currentTarget.select()}
            />
            <Button variant="secondary" onClick={() => void copyLink()}>
              {copied ? "Copied" : "Copy link"}
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function StaffRow({ gymId, member, isSelf, canManage, assignableRoles, onChanged }: {
  gymId: string;
  member: StaffMember;
  isSelf: boolean;
  canManage: boolean;
  assignableRoles: readonly StaffAssignableRole[];
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const manageable = canManage && !isSelf;

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr className="align-top">
      <td className="px-6 py-3">
        <p className="font-medium">
          {member.user.full_name} {isSelf && <span className="text-zinc-500">(you)</span>}
        </p>
        <p className="text-zinc-500">{member.user.email}</p>
        {error && <p className="mt-1 text-red-600 dark:text-red-400" role="alert">{error}</p>}
      </td>
      <td className="px-6 py-3">
        {manageable ? (
          <select
            aria-label={`Role for ${member.user.full_name}`}
            value={member.role}
            disabled={busy}
            onChange={(event) =>
              void run(() => api.staff.update(gymId, member.id, { role: event.target.value as StaffAssignableRole }))
            }
            className="rounded-md border border-zinc-300 bg-white px-2 py-1 dark:border-zinc-700 dark:bg-zinc-900"
          >
            {assignableRoles.map((role) => (
              <option key={role} value={role}>
                {ROLE_LABELS[role]}
              </option>
            ))}
          </select>
        ) : (
          ROLE_LABELS[member.role]
        )}
      </td>
      <td className="px-6 py-3">
        <Badge tone={member.status === "active" ? "green" : "amber"}>{member.status}</Badge>
      </td>
      <td className="px-6 py-3 text-zinc-500">{new Date(member.joined_at).toLocaleDateString()}</td>
      <td className="px-6 py-3 text-right whitespace-nowrap">
        {manageable && (
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() =>
                void run(() =>
                  api.staff.update(gymId, member.id, { status: member.status === "active" ? "suspended" : "active" }),
                )
              }
            >
              {member.status === "active" ? "Suspend" : "Reactivate"}
            </Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => {
                if (window.confirm(`Remove ${member.user.full_name} from this gym?`)) {
                  void run(() => api.staff.remove(gymId, member.id));
                }
              }}
            >
              Remove
            </Button>
          </div>
        )}
      </td>
    </tr>
  );
}

function RevokeButton({ gymId, invitationId, onRevoked }: {
  gymId: string;
  invitationId: string;
  onRevoked: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="flex items-center gap-2">
      {error && <span className="text-sm text-red-600" role="alert">{error}</span>}
      <Button
        variant="secondary"
        loading={busy}
        onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await api.invitations.revoke(gymId, invitationId);
            onRevoked();
          } catch (err) {
            setError(describeError(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        Revoke
      </Button>
    </div>
  );
}
