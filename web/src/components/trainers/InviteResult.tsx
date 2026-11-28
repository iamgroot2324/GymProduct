"use client";

import { formatInGymTime, type TrainerInvite } from "@gymnexus/api-client";
import { useState } from "react";

import { Alert, Button } from "@/components/ui";

/** Shows the result of a trainer invitation. The link contains a secret token and is shown
 * only once (it is never stored), so staff can share it when email delivery is disabled. */
export function InviteResult({ invite }: { invite: TrainerInvite }) {
  const [copied, setCopied] = useState(false);
  const expires = formatInGymTime(invite.expires_at, Intl.DateTimeFormat().resolvedOptions().timeZone);
  if (invite.email_delivery === "queued") {
    return <Alert tone="success">Invitation emailed to {invite.email}. It expires {expires}.</Alert>;
  }
  return (
    <Alert tone="info">
      <p>Email delivery is not configured. Share this one-time link with {invite.email} (expires {expires}):</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <code className="max-w-full break-all rounded bg-white/60 px-2 py-1 text-xs dark:bg-black/30">{invite.invite_url}</code>
        <Button variant="secondary" onClick={() => {
          void navigator.clipboard?.writeText(invite.invite_url).then(() => setCopied(true));
        }}>
          {copied ? "Copied" : "Copy link"}
        </Button>
      </div>
    </Alert>
  );
}
