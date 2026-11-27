# GymNexus AI — Payments, invoices and reminders (Milestone 3)

This document explains how money moves through GymNexus: invoices, manual and online payments,
refunds, the eSewa and Khalti integrations, financial reports and reminders. API details are in
the README; table details are in [DATABASE.md](DATABASE.md).

## Principles

* **Money is never a float.** Every amount is `NUMERIC(12,2)` in PostgreSQL, `Decimal` in Python,
  and a 2-decimal string (`"1499.99"`) in JSON and in the TypeScript client. Rounding is
  half-up to the cent.
* **Only completed payments are revenue.** Pending bank transfers and online checkouts in
  progress are reported separately and never counted as collected.
* **Financial history is never deleted.** Invoices, payments, refunds and gateway events have no
  DELETE path in the API, foreign keys from them are `RESTRICT`, and the database role used by
  the API has no RLS DELETE policy on these tables (a `DELETE` affects 0 rows).
* **The browser is never trusted.** A payment is completed only by a staff action (cash, other,
  approved bank transfer) or by a server-to-server confirmation from the provider.
* **Everything is tenant-scoped** by the permission check *and* by PostgreSQL row-level security.

## Invoices

* Selling a subscription creates an invoice in the same transaction (one live invoice per
  subscription). Subscriptions sold before Milestone 3 can be invoiced with
  `POST /gyms/{gym}/invoices/from-subscription/{subscription_id}`.
* Numbers are gym-specific and gap-free: `{invoice_prefix}{seq:06d}` (default `INV-000001`),
  allocated with an atomic `UPDATE … RETURNING` on `gym_billing_settings`.
* The member's name/code/contact, the gym's business name/address/tax ID, the tax label and
  rate, and the plan line item are **snapshotted** at issue. Later edits to the member, gym,
  plan or tax settings never change an issued invoice.
* Totals: `taxable = subtotal − discount`, `tax = round_half_up(taxable × rate / 100)`,
  `total = taxable + tax`. Tax is configured per gym (`tax_label`, `tax_rate`, default 0 %);
  nothing is hardcoded. Database CHECK constraints keep the totals consistent.
* Status: `issued` → `partially_paid` → `paid`, or `cancelled`. **Overdue** is derived (open with
  `due_date` before the gym's local today) so it never goes stale. `amount_paid` is net of
  refunds, so a refund re-opens the balance.
* Edits after issue are limited to `due_date` and `notes` (audited). Cancelling requires a reason
  and is refused while the invoice holds money (refund first) or has pending payments.
  Cancelling a subscription cancels its invoice automatically when no money is attached.
* PDFs (`/invoices/{id}/pdf`, `/payments/{id}/receipt.pdf`) are rendered server-side with
  fpdf2. Its built-in fonts are Latin-1 only: characters outside it (e.g. Devanagari) print as `?`.

## Manual payments

`POST /gyms/{gym}/invoices/{invoice}/payments` with `method` = `cash`, `bank_transfer` or
`other` (the gym must have the method enabled; `other` needs one of the gym's configured labels).

* **Partial and multiple payments** are allowed. **Overpayment is impossible:** the invoice row
  is locked (`SELECT … FOR UPDATE`) and `amount ≤ total − amount_paid − pending` is enforced
  (`422 overpayment`). There are no credit balances.
* **Idempotency:** send `idempotency_key` (8–100 chars) in the body or an `Idempotency-Key`
  header. A retry with the same key and the same data returns the original payment (200); the
  same key for a different invoice or amount is refused (`409 idempotency_key_reused`). Enforced by a unique
  index on `(gym_id, idempotency_key)`.
* **Cash / other** complete immediately and get a receipt number (`RCPT-000001`).
* **Bank transfers** start `pending` (not revenue) and need a transaction reference. The
  reference is normalised (upper case, no spaces) and unique per gym among live payments, so the
  same transfer cannot be recorded twice. Staff with `payments:verify` approve (→ completed,
  receipt issued) or reject with a reason (→ failed, which frees the reference). An optional
  proof (PDF/JPEG/PNG/WebP ≤ 5 MB, content-sniffed) is stored in PostgreSQL under RLS.
* Pending manual payments can be cancelled with a reason.

## Refunds

`POST /payments/{id}/refunds` (`payments:refund`, owner/manager): full or partial, with a
reason, never more than the remaining refundable amount. Each refund is a separate immutable
row; the payment becomes `partially_refunded` or `refunded`, the invoice's `amount_paid` drops,
and reports subtract refunds in the period they happened. For eSewa/Khalti the money itself must
be returned from the provider's merchant dashboard — GymNexus records it but does not call a
refund API (neither provider documents one for these products).

## Online payments (eSewa, Khalti)

```
staff/member UI ──POST /invoices/{id}/online-payments──▶ API ── creates PENDING payment
       ◀── checkout {method, url, fields} (eSewa: signed form; Khalti: payment_url)
browser ──▶ provider checkout ──redirect──▶ API /payments/{provider}/return
API ──server-to-server status/lookup──▶ provider ──▶ API applies the verified result
API ──303──▶ web /payments/result?outcome=…&payment=…
```

* The **return URL is never trusted**. For eSewa the redirect's `data` payload must carry a
  valid HMAC signature *and* the status API must confirm it; for Khalti the query string
  (including `status=Completed`) is ignored and the lookup API decides.
* A payment completes only if the provider reports success **and the amount matches exactly**.
  A mismatch stays pending with a review note (`amount_mismatch`).
* Each verification is applied under a row lock and only a pending payment can change, so
  duplicate or delayed redirects are harmless (`already_final`); every callback, including
  forged ones, is logged in `payment_gateway_events`.
* A forged or tampered eSewa payload is logged as `invalid_signature` and changes nothing.
* Neither provider documents webhooks for these products, so there is no webhook endpoint.
  Instead a **reconciliation job** (Celery, every 10 minutes) re-verifies online payments that
  have been pending for more than 2 minutes (closed browser, lost redirect).
* "Not found" at the provider (eSewa `NOT_FOUND`) stays pending until the checkout is older than
  `ONLINE_PAYMENT_TIMEOUT_MINUTES` (default 60) — the payer may still be on the provider's page —
  and then becomes failed. If the provider later reports that payment completed, the money is
  recorded (`completed_late`) when the invoice can still accept it; otherwise the payment is
  flagged with instructions to refund the payer (`late_completion_review`). Money taken is never
  silently lost.
* Unauthenticated return URLs locate the payment through a dedicated RLS policy
  (`app.gateway_reference`): the request can see exactly the one payment whose provider reference
  it presented, then switches to that payment's gym context.
* No card or wallet credentials ever touch GymNexus. Secrets live only in server environment
  variables and are never returned by the API (`/finance/gateways` reports only
  configured/environment/enabled).

### eSewa ePay v2

Source: <https://developer.esewa.com.np/pages/Epay> and
<https://developer.esewa.com.np/pages/Test-credentials> (read 2026-11-27).

| | Sandbox (UAT) | Production |
|---|---|---|
| Checkout form (POST) | `https://rc-epay.esewa.com.np/api/epay/main/v2/form` | `https://epay.esewa.com.np/api/epay/main/v2/form` |
| Status API (GET) | `https://rc.esewa.com.np/api/epay/transaction/status/` | `https://esewa.com.np/api/epay/transaction/status/` |
| Credentials | product code `EPAYTEST`, the public UAT secret | merchant code + secret from eSewa |

* Request signature: HMAC-SHA256, base64, over
  `total_amount=…,transaction_uuid=…,product_code=…` (`signed_field_names`). Our
  `transaction_uuid` is the payment id.
* Status values: `COMPLETE` → completed; `PENDING`, `AMBIGUOUS` → stay pending; `NOT_FOUND` →
  pending until the timeout, then failed; `CANCELED` → failed; `FULL_REFUND`/`PARTIAL_REFUND` →
  failed (not collected).
* Test wallet (official Test-credentials page): eSewa ID `9711111111`, `9711111112` or
  `9711111113`, password `Nepal@123`, MPIN `1122` (app only), token `123456`.
* **Documentation discrepancy:** the example signatures printed on the ePay page do not equal
  HMAC-SHA256 of their own example inputs with the published UAT secret. We verified our
  implementation against the live UAT form instead: a request signed by GymNexus was accepted
  (HTTP 302 to the eSewa login page) and the same request with a tampered signature was rejected
  (HTTP 400). A unit test also pins the HMAC to the RFC 4231 test vector.
* Production refuses to start with `EPAYTEST` as the product code.

**Live sandbox results (2026-11-27, eSewa UAT, Edge via Playwright):**

| Step | Result |
|---|---|
| Signed checkout form posted to `rc-epay.esewa.com.np` | accepted; eSewa's page showed merchant EPAYTEST, NPR 100.00 |
| Status API for an open, unpaid checkout | HTTP 200, `status: PENDING` → payment stays pending |
| Payer clicks *Cancel payment* at eSewa | eSewa redirected to our failure URL; our server queried the status API (HTTP 200, `status: NOT_FOUND` — not the documented `CANCELED`) and redirected to `/payments/result?outcome=pending`; the payment stays pending and fails after `ONLINE_PAYMENT_TIMEOUT_MINUTES` |
| Completing a payment (login with the test wallet) | **not automated**: eSewa's sandbox login is protected by Google reCAPTCHA, which we do not bypass. A successful sandbox payment must be done by a person (see below) |

To complete a sandbox payment by hand: set the `ESEWA_*` sandbox variables, set
`PUBLIC_API_URL` to the API address your browser can reach, enable eSewa for the gym, open an
invoice in the web app and choose *Pay with eSewa*, solve the CAPTCHA, sign in with a test eSewa
ID and pay. You land on `/payments/result?outcome=completed`, and the invoice shows the payment
with a receipt number.

### Khalti (KPG-2 web checkout)

Source: <https://docs.khalti.com/khalti-epayment/> (read 2026-11-27).

| | Sandbox | Production |
|---|---|---|
| API base | `https://dev.khalti.com/api/v2` | `https://khalti.com/api/v2` |
| Merchant dashboard (keys) | `https://test-admin.khalti.com` | `https://admin.khalti.com` |

* `POST /epayment/initiate/` with `Authorization: Key <live secret key>`, amount in paisa
  (minimum Rs 10 = 1000 paisa), returns `pidx` and `payment_url`; the browser is sent there.
* `POST /epayment/lookup/` decides: only `Completed` is success; `Pending`/`Initiated` stay
  pending; `Expired`/`User canceled` (returned with HTTP 400) → failed; `Refunded`/`Partially
  refunded` → failed (not collected).
* **Credentials required:** Khalti publishes no shared sandbox key. To test, create a merchant
  account at test-admin.khalti.com, copy its *live secret key* into `KHALTI_SECRET_KEY` and keep
  `KHALTI_ENVIRONMENT=sandbox`. Test wallets: `9800000000`–`9800000005`, MPIN `1111`,
  OTP `987654`.
* The Khalti integration is covered by automated tests against a simulated provider that follows
  the documented request/response formats. It has **not** been run against Khalti's sandbox,
  because no sandbox key was available.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PUBLIC_API_URL` | `http://localhost:8000` | base of the provider return URLs (must be reachable by the payer's browser) |
| `WEB_APP_URL` | `http://localhost:3000` | where the payer lands after verification (`/payments/result`) |
| `ESEWA_ENVIRONMENT` / `ESEWA_PRODUCT_CODE` / `ESEWA_SECRET_KEY` | `sandbox` / – / – | eSewa disabled when the secret is empty |
| `KHALTI_ENVIRONMENT` / `KHALTI_SECRET_KEY` | `sandbox` / – | Khalti disabled when the key is empty |
| `GATEWAY_TIMEOUT_SECONDS` | `15` | provider HTTP timeout |
| `ONLINE_PAYMENT_TIMEOUT_MINUTES` | `60` | when "not found" becomes failed |

Each gym additionally chooses which methods it accepts (`enabled_methods` in finance settings);
an online method works only when it is both configured on the server and enabled for the gym.

## Financial reports

`/finance/summary`, `/finance/revenue?granularity=day|month` and `/finance/export.csv`
(`finance:read`, owner/manager). Periods are the gym's local dates.

* **Collected** = completed payments by `paid_at`; **refunded** = refunds by `refunded_at`;
  **net** = collected − refunded. Method breakdown and top plans use the same rules.
* **Outstanding** = open invoices' unpaid balances now; **overdue** = the part past due.
* **Pending** bank transfers (count + amount) and pending online payments are separate figures.
* The CSV escapes cells beginning with `= + - @` (spreadsheet formula injection) and is
  served with `Cache-Control: private, no-store`.

## Reminders and notifications

A Celery worker with an embedded beat schedule (`docker compose up worker`, or
`celery -A app.worker worker --beat`; on Windows add `--pool=solo`) runs:

| Task | Schedule | What it does |
|---|---|---|
| `gymnexus.run_reminders` | hourly (:05) | membership expiring (within `expiry_reminder_days`), expired (last 7 days), invoice due soon (within `due_reminder_days`), invoice overdue (at most weekly), failed online payment |
| `gymnexus.reconcile_online_payments` | every 10 min | re-verify pending eSewa/Khalti payments |

Transient database/Redis/network errors are retried with exponential backoff.

* Every reminder has a dedupe key; a unique `(gym_id, channel, dedupe_key)` constraint with
  `INSERT … ON CONFLICT DO NOTHING` guarantees it is created once, however often the job runs.
* Each reminder becomes an **in-app** notification for staff (`/notifications`, mark as read).
* An **email** to the member is added only if the gym enabled email reminders, the member's
  consent is recorded (`PUT /members/{id}/notification-preferences`, audited with who recorded
  it and when) and the member has an email address. Delivery uses the SMTP settings; failures are
  stored with the error and retried on later runs, at most 3 attempts.
* Staff with `finance:settings` can run reminders immediately (`POST /reminders/run`).
* Tests use a recording email sender; no real email is ever sent by the test suite.

## Permissions

| Permission | Owner | Manager | Receptionist | Trainer |
|---|:-:|:-:|:-:|:-:|
| `payments:read`, `invoices:read`, `notifications:read` | ✓ | ✓ | ✓ | |
| `payments:record` (cash/transfer/other, start online checkout, cancel pending, re-verify online, upload proof) | ✓ | ✓ | ✓ | |
| `payments:verify` (approve/reject bank transfers) | ✓ | ✓ | | |
| `payments:refund` | ✓ | ✓ | | |
| `invoices:manage` (edit due date/notes, cancel, invoice old subscriptions) | ✓ | ✓ | | |
| `finance:read` (reports, CSV) | ✓ | ✓ | | |
| `finance:settings` (tax, numbering, methods, reminders, run reminders) | ✓ | ✓ | | |

Every state change writes an audit event in the same transaction (settings updated, invoice
issued/updated/cancelled, payment recorded/approved/rejected/cancelled/completed/failed/refunded,
proof uploaded, online payment initiated, notification preferences updated, reminders run).
