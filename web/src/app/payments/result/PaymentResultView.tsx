"use client";

import { PAYMENT_OUTCOME_MESSAGES, type PaymentReturnOutcome } from "@gymnexus/api-client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { AuthLayout } from "@/components/AuthLayout";
import { Alert } from "@/components/ui";

const SUCCESS: ReadonlySet<string> = new Set(["completed", "completed_late"]);
const WAITING: ReadonlySet<string> = new Set(["pending", "provider_unreachable", "amount_mismatch", "late_completion_review"]);

/**
 * Landing page after an eSewa/Khalti checkout. The API has already verified the payment with
 * the provider server-to-server before redirecting here; this page only displays that result.
 * The `outcome` text is chosen from a fixed list, so a crafted URL cannot display anything else
 * (and changes nothing: payment state lives only on the server).
 */
export function PaymentResultView() {
  const params = useSearchParams();
  const raw = params.get("outcome") ?? "";
  const paymentId = params.get("payment");
  const known = Object.hasOwn(PAYMENT_OUTCOME_MESSAGES, raw);
  const outcome = (known ? raw : "invalid_callback") as PaymentReturnOutcome;
  const success = SUCCESS.has(outcome); // "already_final" may also mean failed: never shown as success
  const tone = success ? "success" : WAITING.has(outcome) || outcome === "already_final" ? "info" : "error";
  const title = success ? "Payment received" : WAITING.has(outcome) ? "Payment being confirmed" : outcome === "already_final" ? "Payment already processed" : "Payment not completed";
  const isUuid = paymentId !== null && /^[0-9a-f-]{36}$/i.test(paymentId);

  return (
    <AuthLayout title={title} subtitle="Verified directly with the payment provider by GymNexus.">
      <div className="space-y-4">
        <Alert tone={tone}>{PAYMENT_OUTCOME_MESSAGES[outcome]}</Alert>
        {outcome === "already_final" && (
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            Staff can see whether it was completed or failed on the payment&apos;s page.
          </p>
        )}
        {isUuid ? (
          <Link href={`/dashboard/payments/${paymentId}`}
            className="block text-center font-medium text-emerald-700 hover:underline dark:text-emerald-400">
            View payment details (staff sign-in required)
          </Link>
        ) : (
          <p className="text-center text-sm text-zinc-500">You can close this page.</p>
        )}
      </div>
    </AuthLayout>
  );
}
