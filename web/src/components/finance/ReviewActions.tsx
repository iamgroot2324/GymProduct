"use client";

import { describeError, validateReason, type Payment } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui";
import { api } from "@/lib/api";
import { inputClass, linkClass } from "@/lib/finance";

/** Approve / reject a pending bank transfer (payments:verify). */
export function ReviewActions({ gymId, payment, onDone }: {
  gymId: string;
  payment: Payment;
  onDone: (message: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function approve() {
    setBusy("approve");
    setError(null);
    try {
      const result = await api.payments.approve(gymId, payment.id);
      onDone(`Transfer ${payment.reference ?? ""} approved. Receipt ${result.receipt_number ?? ""} issued.`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(null);
    }
  }

  async function reject() {
    const problem = validateReason(reason);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy("reject");
    setError(null);
    try {
      await api.payments.reject(gymId, payment.id, reason.trim());
      onDone(`Transfer ${payment.reference ?? ""} rejected.`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="min-w-48 space-y-2">
      {rejecting ? (
        <div className="space-y-2">
          <label>
            <span className="sr-only">Rejection reason</span>
            <input value={reason} maxLength={300} onChange={(event) => setReason(event.target.value)}
              placeholder="Reason (required)" className={inputClass} />
          </label>
          <div className="flex gap-2">
            <Button variant="danger" loading={busy === "reject"} onClick={() => void reject()}>Reject</Button>
            <Button variant="ghost" onClick={() => setRejecting(false)}>Back</Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button loading={busy === "approve"} disabled={busy !== null} onClick={() => void approve()}>Approve</Button>
          <Button variant="secondary" disabled={busy !== null} onClick={() => setRejecting(true)}>Reject</Button>
          <Link href={`/dashboard/payments/${payment.id}`} className={`${linkClass} self-center text-sm`}>Details</Link>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
