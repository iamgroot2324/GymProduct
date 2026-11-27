"use client";

import {
  MEMBERSHIP_STATE_LABELS,
  MEMBER_STATUS_LABELS,
  hasPermission,
  type MemberListParams,
  type MemberStatus,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert, Badge, Card, FullPageSpinner, Pagination, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { MEMBERSHIP_TONES, MEMBER_STATUS_TONES, formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;
const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

export default function MembersPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "members:read");
  const canCreate = hasPermission(activeMembership, "members:create");
  const contactVisible = hasPermission(activeMembership, "members:read_contact");

  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<MemberStatus | "">("");
  const [membership, setMembership] = useState<MemberListParams["membership"] | "">("");
  const [sort, setSort] = useState<NonNullable<MemberListParams["sort"]>>("-created_at");
  const [offset, setOffset] = useState(0);

  // Debounce typing so every keystroke doesn't hit the API.
  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const params: MemberListParams = {
    q: q || undefined,
    status: status || undefined,
    membership: membership || undefined,
    sort,
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `members:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.members.list(gymId, params),
  );
  const stats = useApiData(canRead ? `member-stats:${gymId}` : null, () => api.members.stats(gymId));

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to members.</Alert>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Members</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">People who train at {activeMembership.gym.name}.</p>
        </div>
        {canCreate && (
          <Link href="/dashboard/members/new"
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            Add member
          </Link>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Total members" value={stats.data?.total} />
        <StatCard label="Active members" value={stats.data?.active} tone="green" />
        <StatCard label="Current memberships" value={stats.data?.active_memberships} tone="green"
          hint={stats.data ? `${stats.data.expiring_soon} ending within 7 days` : undefined} />
        <StatCard label="Expired memberships" value={stats.data?.expired_memberships} tone="red" />
      </div>

      <Card>
        <div className="flex flex-wrap gap-3">
          <label className="min-w-56 flex-1">
            <span className="sr-only">Search members</span>
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
              placeholder={contactVisible ? "Search name, code, email or phone…" : "Search name or member code…"}
              className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <label>
            <span className="sr-only">Member status</span>
            <select value={status} className={selectClass}
              onChange={(event) => { setStatus(event.target.value as MemberStatus | ""); setOffset(0); }}>
              <option value="">All statuses</option>
              {Object.entries(MEMBER_STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Membership</span>
            <select value={membership} className={selectClass}
              onChange={(event) => { setMembership(event.target.value as MemberListParams["membership"] | ""); setOffset(0); }}>
              <option value="">Any membership</option>
              <option value="active">Current membership</option>
              <option value="expired">Expired membership</option>
              <option value="none">No plan yet</option>
            </select>
          </label>
          <label>
            <span className="sr-only">Sort by</span>
            <select value={sort} className={selectClass}
              onChange={(event) => setSort(event.target.value as NonNullable<MemberListParams["sort"]>)}>
              <option value="-created_at">Newest first</option>
              <option value="full_name">Name A–Z</option>
              <option value="-full_name">Name Z–A</option>
              <option value="-joined_on">Joined (latest)</option>
              <option value="joined_on">Joined (earliest)</option>
              <option value="member_code">Member code</option>
            </select>
          </label>
        </div>

        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading members…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">
              {q || status || membership ? "No members match these filters." : "No members yet. Add your first member."}
            </p>
          ) : (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Member</th>
                    {contactVisible && <th scope="col" className="px-6 py-2">Contact</th>}
                    <th scope="col" className="px-6 py-2">Status</th>
                    <th scope="col" className="px-6 py-2">Membership</th>
                    <th scope="col" className="px-6 py-2">Joined</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data?.items.map((member) => (
                    <tr key={member.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/members/${member.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                          {member.full_name}
                        </Link>
                        <p className="font-mono text-xs text-zinc-500">{member.member_code}</p>
                      </td>
                      {contactVisible && (
                        <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">
                          <p>{member.phone ?? "—"}</p>
                          <p className="text-xs">{member.email ?? ""}</p>
                        </td>
                      )}
                      <td className="px-6 py-3">
                        <Badge tone={MEMBER_STATUS_TONES[member.status]}>{MEMBER_STATUS_LABELS[member.status]}</Badge>
                      </td>
                      <td className="px-6 py-3">
                        <Badge tone={MEMBERSHIP_TONES[member.membership.status]}>
                          {MEMBERSHIP_STATE_LABELS[member.membership.status]}
                        </Badge>
                        {member.membership.end_date && (
                          <p className="mt-1 text-xs text-zinc-500">
                            {member.membership.plan_name} · until {formatDate(member.membership.end_date)}
                          </p>
                        )}
                      </td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDate(member.joined_on)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
