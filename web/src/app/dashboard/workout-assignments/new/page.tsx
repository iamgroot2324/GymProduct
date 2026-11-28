"use client";

import {
  ASSIGNMENT_KIND_LABELS,
  describeError,
  hasPermission,
  type AssignmentKind,
  type GymMember,
} from "@gymnexus/api-client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { Alert, Button, Card, FullPageSpinner, SelectField, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export default function NewAssignmentPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading…" />}>
      <AssignFlow />
    </Suspense>
  );
}

/** Assign flow: choose the member, a published plan (and version), optionally a trainer. */
function AssignFlow() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "workouts:manage");
  const isTrainer = activeMembership?.role === "trainer";

  const [member, setMember] = useState<GymMember | null>(null);
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<GymMember[]>([]);
  const [planId, setPlanId] = useState("");
  const [version, setVersion] = useState("");
  const [kind, setKind] = useState<AssignmentKind>(isTrainer ? "personal" : "general");
  const [trainerId, setTrainerId] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [instructions, setInstructions] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const presetMember = params.get("member_id");
  useEffect(() => {
    if (!gymId || !presetMember) return;
    api.members.get(gymId, presetMember).then(setMember, () => undefined);
  }, [gymId, presetMember]);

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

  const plans = useApiData(gymId && canManage ? `assignable-plans:${gymId}` : null, () =>
    api.workoutPlans.list(gymId, { status: "published", sort: "name", limit: 100 }),
  );
  const versions = useApiData(planId ? `plan-versions:${planId}` : null, () => api.workoutPlans.versions(gymId, planId));
  const memberTrainers = useApiData(member && !isTrainer ? `member-trainers:${member.id}` : null, () =>
    api.trainers.memberTrainers(gymId, member?.id ?? ""),
  );

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Your role does not allow assigning workout plans.</Alert>;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!member || !planId) {
      setError("Choose a member and a published plan.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await api.workoutAssignments.create(gymId, {
        member_id: member.id,
        plan_id: planId,
        version: version ? Number(version) : null,
        kind,
        trainer_id: isTrainer ? null : trainerId || null,
        start_date: startDate || null,
        end_date: endDate || null,
        instructions: instructions.trim() || null,
      });
      router.push(`/dashboard/workout-assignments/${created.id}`);
    } catch (err) {
      setError(describeError(err));
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Assign a workout plan</h1>
      <Card description={isTrainer ? "You can assign plans to members linked to you; you will be their trainer." : undefined}>
        <form onSubmit={submit} className="space-y-5" noValidate>
          {error && <Alert tone="error">{error}</Alert>}
          <div>
            <p className="mb-1 text-sm font-medium">Member</p>
            {member ? (
              <div className="flex items-center justify-between rounded-md border border-zinc-200 px-3 py-2 text-sm dark:border-zinc-700">
                <span>{member.full_name} <span className="font-mono text-xs text-zinc-500">{member.member_code}</span></span>
                <Button variant="ghost" onClick={() => { setMember(null); setTrainerId(""); }}>Change</Button>
              </div>
            ) : (
              <>
                <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search active members…"
                  aria-label="Search members"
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

          <div className="grid gap-4 sm:grid-cols-2">
            <SelectField label="Published plan" name="plan_id" value={planId}
              options={[{ value: "", label: plans.loading ? "Loading…" : "Choose a plan" },
                ...(plans.data?.items ?? []).map((p) => ({ value: p.id, label: `${p.name} (v${p.current_version})` }))]}
              onChange={(e) => { setPlanId(e.target.value); setVersion(""); }} />
            <SelectField label="Version" name="version" value={version} disabled={!planId}
              options={[{ value: "", label: "Latest published" },
                ...(versions.data ?? []).map((v) => ({ value: String(v.version), label: `Version ${v.version} · ${v.name}` }))]}
              onChange={(e) => setVersion(e.target.value)} />
            <SelectField label="Type" name="kind" value={kind}
              options={Object.entries(ASSIGNMENT_KIND_LABELS).map(([value, label]) => ({ value, label }))}
              onChange={(e) => setKind(e.target.value as AssignmentKind)} />
            {!isTrainer && (
              <SelectField label="Trainer" name="trainer_id" value={trainerId} disabled={!member}
                hint={member && memberTrainers.data?.length === 0 ? "No trainer is linked to this member." : "Only trainers linked to the member."}
                options={[{ value: "", label: kind === "personal" ? "Choose a trainer" : "No trainer" },
                  ...(memberTrainers.data ?? []).map((l) => ({ value: l.trainer_id, label: l.trainer_name }))]}
                onChange={(e) => setTrainerId(e.target.value)} />
            )}
            <TextField label="Start date" name="start_date" type="date" hint="Default: today" value={startDate}
              onChange={(e) => setStartDate(e.target.value)} />
            <TextField label="End date" name="end_date" type="date" hint="Default: start + plan duration" value={endDate}
              onChange={(e) => setEndDate(e.target.value)} />
          </div>
          {plans.data && plans.data.items.length === 0 && <Alert tone="info">There are no published plans yet. Publish a plan first.</Alert>}
          <TextAreaField label="Member-specific instructions" name="instructions" rows={3} maxLength={2000} value={instructions}
            onChange={(e) => setInstructions(e.target.value)} />
          <div className="flex justify-end">
            <Button type="submit" loading={busy}>Assign plan</Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
