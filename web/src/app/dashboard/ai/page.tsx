"use client";

import { describeError, hasPermission, type AiConsentInput } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner, StatCard, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

/** AI hub: features available to this role, consent controls, usage and gym AI settings. */
export default function AiHubPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "ai:use");
  const isAdmin = hasPermission(activeMembership, "ai:admin");
  const status = useApiData(allowed ? `ai-status:${gymId}` : null, () => api.ai.status(gymId));
  const consent = useApiData(allowed ? `ai-consent:${gymId}` : null, () => api.ai.consent(gymId));
  const usage = useApiData(allowed ? `ai-usage:${gymId}` : null, () => api.ai.myUsage(gymId));
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">AI features are not available for your role.</Alert>;
  if (consent.loading && !consent.data) return <FullPageSpinner label="Loading AI settings…" />;

  const role = activeMembership.role;
  const isMember = Boolean(activeMembership.member_id);
  const features = [
    { href: "/dashboard/ai/chat?feature=fitness_coach", title: "AI Fitness Coach", text: "Ask training questions; answers cite your gym's approved materials.", show: true },
    { href: "/dashboard/ai/chat?feature=nutrition", title: "AI Nutrition Assistant", text: "General nutrition help that respects your preferences.", show: true },
    { href: "/dashboard/ai/recommendations", title: "Workout recommendations", text: "Explained, rule-based sessions and exercise alternatives.", show: hasPermission(activeMembership, "workouts:read") || isMember },
    { href: "/dashboard/ai/progress", title: "Progress predictions", text: "Trends from logged workouts with uncertainty ranges.", show: hasPermission(activeMembership, "workouts:read") || isMember },
    { href: "/dashboard/ai/trainer", title: "AI Trainer Assistant", text: "Member summaries, reports and plan drafts for review.", show: hasPermission(activeMembership, "workouts:read") && ["owner", "manager", "trainer"].includes(role) },
    { href: "/dashboard/ai/business", title: "Business insights", text: "Membership, revenue, attendance and trainer metrics.", show: isAdmin },
    { href: "/dashboard/ai/knowledge", title: "Knowledge base", text: "Upload and approve fitness documents for AI answers.", show: hasPermission(activeMembership, "knowledge:manage") },
  ].filter((f) => f.show);

  async function saveConsent(input: AiConsentInput) {
    setSaving(true);
    setMessage(null);
    try {
      await api.ai.setConsent(gymId, input);
      consent.reload();
      setMessage({ tone: "success", text: "Your AI privacy settings were saved." });
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
    } finally {
      setSaving(false);
    }
  }

  async function deleteAll() {
    if (!window.confirm("Delete all your AI conversations? This cannot be undone.")) return;
    try {
      await api.ai.deleteMyData(gymId);
      setMessage({ tone: "success", text: "All your AI conversations were deleted." });
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
    }
  }

  const c = consent.data;
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">AI features</h1>
      {status.data && !status.data.gym_enabled && <Alert tone="warning">AI features are turned off for this gym.</Alert>}
      {status.data && status.data.gym_enabled && !status.data.replies_available && (
        <Alert tone="info">AI chat replies are not configured on this server yet; rule-based features still work.</Alert>
      )}
      {consent.error && <Alert tone="error">{consent.error}</Alert>}
      {message && <Alert tone={message.tone}>{message.text}</Alert>}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {features.map((f) => (
          <Link key={f.href} href={f.href} className="rounded-lg border border-zinc-200 bg-white p-4 hover:border-emerald-500 dark:border-zinc-800 dark:bg-zinc-900">
            <p className="font-semibold">{f.title}</p>
            <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">{f.text}</p>
          </Link>
        ))}
      </div>

      {c && (
        <Card title="Your AI privacy settings" description="AI is opt-in. You can change or withdraw consent at any time.">
          <div className="space-y-3 text-sm">
            {(
              [
                ["ai_enabled", "Use AI features", "Required for any AI feature."],
                ["personal_data_enabled", "Use my fitness data", "Lets AI use your workouts, plan and nutrition preferences for personalised answers."],
                ["history_enabled", "Keep my conversation history", `Otherwise chats are temporary and deleted after ${c.temporary_retention_hours} hours.`],
              ] as const
            ).map(([key, label, hint]) => (
              <label key={key} className="flex items-start gap-3">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={c[key]}
                  disabled={saving || (key !== "ai_enabled" && !c.ai_enabled)}
                  onChange={(e) =>
                    void saveConsent({
                      ai_enabled: key === "ai_enabled" ? e.target.checked : c.ai_enabled,
                      personal_data_enabled: key === "personal_data_enabled" ? e.target.checked : key === "ai_enabled" && !e.target.checked ? false : c.personal_data_enabled,
                      history_enabled: key === "history_enabled" ? e.target.checked : key === "ai_enabled" && !e.target.checked ? false : c.history_enabled,
                    })
                  }
                />
                <span>
                  <span className="font-medium">{label}</span>
                  <span className="block text-zinc-500">{hint}</span>
                </span>
              </label>
            ))}
            <p className="text-xs text-zinc-500">Turning off history deletes your saved conversations.</p>
          </div>
        </Card>
      )}

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="AI requests this month" value={usage.data ? String(usage.data.requests_this_month) : "—"} hint={usage.data?.monthly_user_limit ? `Limit ${usage.data.monthly_user_limit}` : "No personal limit"} />
        <StatCard label="Model" value={status.data?.model ?? "—"} hint={status.data ? `Provider: ${status.data.provider}` : undefined} />
        <div className="flex items-end">
          <Button variant="danger" onClick={() => void deleteAll()}>Delete all my AI conversations</Button>
        </div>
      </div>

      {isAdmin && <GymAiSettings gymId={gymId} />}
    </div>
  );
}

function GymAiSettings({ gymId }: { gymId: string }) {
  const settings = useApiData(`ai-settings:${gymId}`, () => api.ai.settings(gymId));
  const [userLimit, setUserLimit] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const s = settings.data;
  if (!s) return settings.error ? <Alert tone="error">{settings.error}</Alert> : null;

  async function update(body: Parameters<typeof api.ai.updateSettings>[1]) {
    setBusy(true);
    setError(null);
    try {
      await api.ai.updateSettings(gymId, body);
      settings.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Gym AI settings" description="Owners and managers only.">
      {error && <Alert tone="error">{error}</Alert>}
      <div className="flex flex-wrap items-end gap-4 text-sm">
        <div>
          <p className="font-medium">AI for this gym</p>
          <div className="mt-1 flex items-center gap-2">
            <Badge tone={s.enabled ? "green" : "neutral"}>{s.enabled ? "On" : "Off"}</Badge>
            <Button variant="secondary" loading={busy} onClick={() => void update({ enabled: !s.enabled })}>
              {s.enabled ? "Turn off" : "Turn on"}
            </Button>
          </div>
        </div>
        <TextField
          name="monthly-user-limit"
          label="Monthly requests per user"
          type="number"
          min={1}
          value={userLimit ?? String(s.monthly_user_limit ?? "")}
          onChange={(e) => setUserLimit(e.target.value)}
        />
        <Button variant="secondary" loading={busy} onClick={() => void update({ monthly_user_limit: userLimit ? Number(userLimit) : null })}>
          Save limit
        </Button>
        <p className="text-zinc-500">Provider: {s.provider} {s.provider_configured ? "(configured)" : "(not configured)"}</p>
      </div>
    </Card>
  );
}
