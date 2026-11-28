"use client";

import {
  PLAN_STATUS_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { PlanContentView } from "@/components/plans/PlanContentView";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const linkButton =
  "rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800";

export function PlanDetail() {
  const { planId } = useParams<{ planId: string }>();
  const router = useRouter();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const timezone = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "workouts:read");
  const canManage = hasPermission(activeMembership, "workouts:manage");
  const plan = useApiData(gymId && canRead ? `plan:${planId}` : null, () => api.workoutPlans.get(gymId, planId));
  const versions = useApiData(gymId && canRead ? `plan-versions:${planId}` : null, () => api.workoutPlans.versions(gymId, planId));
  const [view, setView] = useState<"published" | "draft">("published");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [copyName, setCopyName] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to workout plans.</Alert>;
  if (plan.loading && !plan.data) return <FullPageSpinner label="Loading plan…" />;
  if (plan.error || !plan.data) return <Alert tone="error">{plan.error ?? "Plan not found."}</Alert>;
  const p = plan.data;
  const shown = view === "draft" || !p.published ? p.draft : p.published.content;

  async function act(action: () => Promise<{ id: string }>, goTo?: (id: string) => string) {
    setBusy(true);
    setError(null);
    try {
      const result = await action();
      if (goTo) router.push(goTo(result.id));
      else {
        plan.reload();
        versions.reload();
      }
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <Link href="/dashboard/workout-plans" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Workout plans</Link>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{p.name}</h1>
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge tone={p.status === "published" ? "green" : p.status === "draft" ? "amber" : "neutral"}>{PLAN_STATUS_LABELS[p.status]}</Badge>
            {p.current_version > 0 && <Badge tone="neutral">Version {p.current_version}</Badge>}
            {p.status === "published" && p.has_draft && <Badge tone="amber">Unpublished changes</Badge>}
            <Badge tone="neutral">{p.owner_trainer ? `Owner: ${p.owner_trainer.full_name}` : "Gym plan"}</Badge>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {p.can_edit && p.status !== "archived" && p.has_draft && (
            <Link href={`/dashboard/workout-plans/${p.id}/builder`} className={linkButton}>Open builder</Link>
          )}
          {p.can_edit && p.status === "published" && !p.has_draft && (
            <Button variant="secondary" loading={busy}
              onClick={() => act(() => api.workoutPlans.newVersion(gymId, p.id, p.revision), (id) => `/dashboard/workout-plans/${id}/builder`)}>
              Edit (new version)
            </Button>
          )}
          {p.can_edit && p.has_draft && p.publish_issues.length === 0 && p.status !== "archived" && (
            <Button loading={busy} onClick={() => act(() => api.workoutPlans.publish(gymId, p.id, p.revision))}>
              Publish {p.current_version ? `version ${p.current_version + 1}` : ""}
            </Button>
          )}
          {canManage && <Button variant="secondary" onClick={() => setCopyName(`Copy of ${p.name}`.slice(0, 120))}>Duplicate</Button>}
          {p.can_edit && (
            <Button variant={p.status === "archived" ? "secondary" : "danger"} onClick={() => setConfirmArchive(true)}>
              {p.status === "archived" ? "Restore" : "Archive"}
            </Button>
          )}
        </div>
      </div>

      {error && <Alert tone="error">{error}</Alert>}
      {copyName !== null && (
        <Card title="Duplicate plan">
          <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => {
            e.preventDefault();
            void act(() => api.workoutPlans.duplicate(gymId, p.id, copyName), (id) => `/dashboard/workout-plans/${id}`);
          }}>
            <div className="min-w-64 flex-1">
              <TextField label="Name of the copy" name="copy_name" maxLength={120} value={copyName} onChange={(e) => setCopyName(e.target.value)} />
            </div>
            <Button type="submit" loading={busy}>Create copy</Button>
            <Button variant="ghost" onClick={() => setCopyName(null)}>Cancel</Button>
          </form>
        </Card>
      )}
      {confirmArchive && (
        <div role="alertdialog" className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm dark:border-amber-700 dark:bg-amber-950">
          <p className="font-medium">{p.status === "archived" ? `Restore ${p.name}?` : `Archive ${p.name}?`}</p>
          <p className="mt-1">
            {p.status === "archived"
              ? "It returns to the plan library."
              : "It is hidden from the library and cannot be edited. Its versions and history are kept."}
          </p>
          <div className="mt-3 flex gap-2">
            <Button loading={busy} variant={p.status === "archived" ? "primary" : "danger"} onClick={() => {
              setConfirmArchive(false);
              void act(() => (p.status === "archived" ? api.workoutPlans.restore(gymId, p.id) : api.workoutPlans.archive(gymId, p.id)));
            }}>
              {p.status === "archived" ? "Restore plan" : "Archive plan"}
            </Button>
            <Button variant="ghost" onClick={() => setConfirmArchive(false)}>Cancel</Button>
          </div>
        </div>
      )}
      {p.has_draft && p.publish_issues.length > 0 && p.can_edit && (
        <Alert tone="info">
          Before publishing: <ul className="list-disc pl-5">{p.publish_issues.map((i) => <li key={i}>{i}</li>)}</ul>
        </Alert>
      )}

      {p.published && p.draft && (
        <div className="flex gap-2" role="tablist">
          {(["published", "draft"] as const).map((v) => (
            <Button key={v} variant={view === v ? "primary" : "secondary"} aria-selected={view === v} role="tab" onClick={() => setView(v)}>
              {v === "published" ? `Published (v${p.current_version})` : "Unpublished draft"}
            </Button>
          ))}
        </div>
      )}
      {shown ? <PlanContentView content={shown} /> : <p className="text-sm text-zinc-500">No content.</p>}

      <Card title="Version history">
        {versions.error && <Alert tone="error">{versions.error}</Alert>}
        {versions.data && versions.data.length === 0 && <p className="text-sm text-zinc-500">Not published yet.</p>}
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {versions.data?.map((v) => (
            <li key={v.version} className="flex justify-between py-2">
              <Link href={`/dashboard/workout-plans/${p.id}/versions/${v.version}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                Version {v.version} · {v.name}
              </Link>
              <span className="text-zinc-500">{formatInGymTime(v.created_at, timezone)}{v.created_by_name ? ` by ${v.created_by_name}` : ""}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
