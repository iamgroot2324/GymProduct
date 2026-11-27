"use client";

import { hasPermission } from "@gymnexus/api-client";

import { Alert, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

function summarize(details: Record<string, unknown>): string {
  return Object.entries(details)
    .map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : String(value)}`)
    .join(" · ");
}

export default function AuditLogPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "audit:read");
  const logs = useApiData(canRead ? `audit:${gymId}` : null, () => api.audit.list(gymId, { limit: 100 }));

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role cannot view the audit log.</Alert>;

  return (
    <Card title="Audit log" description="Security and administration events for this gym, newest first.">
      {logs.error && <Alert tone="error">{logs.error}</Alert>}
      {logs.loading && !logs.data ? (
        <FullPageSpinner label="Loading events…" />
      ) : (
        <ol className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {logs.data?.items.map((entry) => (
            <li key={entry.id} className="grid gap-1 py-3 text-sm sm:grid-cols-[12rem_1fr]">
              <time dateTime={entry.occurred_at} className="text-zinc-500">
                {new Date(entry.occurred_at).toLocaleString()}
              </time>
              <div>
                <p>
                  <span className="font-mono text-xs font-semibold">{entry.action}</span>
                  {entry.actor && <span className="text-zinc-600 dark:text-zinc-400"> by {entry.actor.full_name}</span>}
                </p>
                {Object.keys(entry.details).length > 0 && (
                  <p className="mt-0.5 text-xs break-all text-zinc-500">{summarize(entry.details)}</p>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
