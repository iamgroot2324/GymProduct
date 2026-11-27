"use client";

import { hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/finance/FinanceTabs";
import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { ReviewActions } from "@/components/finance/ReviewActions";
import { Alert, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { linkClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;

export default function PendingTransfersPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "payments:read");
  const canVerify = hasPermission(activeMembership, "payments:verify");
  const [offset, setOffset] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const list = useApiData(canRead ? `pending-transfers:${gymId}:${offset}` : null, () =>
    api.payments.list(gymId, { status: "pending", method: "bank_transfer", limit: PAGE_SIZE, offset }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to payments.</Alert>;

  return (
    <div className="space-y-6">
      <PageHeader title="Pending bank transfers"
        description="Check each reference against your bank statement before approving. Pending transfers are not revenue." />
      {notice && <Alert tone="success">{notice}</Alert>}
      {!canVerify && <Alert tone="info">Only owners and managers can approve or reject transfers.</Alert>}
      <Card>
        {list.error && <Alert tone="error">{list.error}</Alert>}
        {list.loading && !list.data ? (
          <FullPageSpinner label="Loading pending transfers…" />
        ) : list.data && list.data.items.length === 0 ? (
          <p className="py-10 text-center text-sm text-zinc-500">No bank transfers are waiting for verification.</p>
        ) : (
          list.data && (
            <PaymentsTable payments={list.data.items}
              actions={canVerify ? (payment) => (
                <ReviewActions gymId={gymId} payment={payment}
                  onDone={(text) => { setNotice(text); list.reload(); }} />
              ) : (payment) => <Link href={`/dashboard/payments/${payment.id}`} className={linkClass}>Details</Link>} />
          )
        )}
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
