# GymNexus AI — Database reference

PostgreSQL 17, managed with Alembic (`backend/alembic/versions`). Never edit an applied
migration; add a new revision. `alembic check` (run in CI/locally) must report no drift
between the SQLAlchemy models and the migrations.

| Revision | Contents |
|---|---|
| `0001_identity_tenancy` | users, organizations, gyms, gym_memberships, staff_invitations, auth_sessions, refresh_tokens, audit_logs, RLS helper functions and policies |
| `0002_members_plans_subs` | gyms.member_seq, members, member_photos, membership_plans, member_subscriptions, `btree_gist` no-overlap constraint, RLS policies |
| `0003_payments_finance` | gym_billing_settings, invoices, invoice_items, payments, payment_proofs, payment_refunds, payment_gateway_events, notifications, member_notification_preferences, `app_gateway_reference()` and `app_active_gym_ids()` functions, RLS policies |
| `0004_attendance` | attendance_records, attendance_events, attendance_qr_credentials, attendance_scan_attempts, gym_memberships.member_id, staff_invitations.member_id (+ role 'member'), member_subscriptions.max_visits (backfilled), new notification kinds, RLS policies |

## Roles and row-level security

* Migrations run as the schema owner (`gymnexus_owner`); the API connects as
  `gymnexus_app` (no superuser, no `BYPASSRLS`, not a table owner).
* Per transaction the API sets `app.current_user_id`, `app.current_gym_id` and (for invitation
  look-ups) `app.invitation_token_hash` with `set_config(..., true)`.
* Every tenant table has RLS enabled. Milestone 2 tables use one policy for all commands:
  `USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id())`.
* Milestone 3 financial tables get **per-command** policies and deliberately **no DELETE
  policy**, so the application role cannot delete financial history (a `DELETE` matches 0 rows).
  `invoice_items`, `payment_refunds` and `payment_gateway_events` are insert/select only
  (immutable). Settings, notifications and preferences use the single all-commands policy.
* `payments` SELECT additionally allows `provider_reference = app_gateway_reference()`: an
  unauthenticated provider return URL sets `app.gateway_reference` and can read exactly that
  one payment, then the API switches to the payment's gym context.
* `app_active_gym_ids()` (SECURITY DEFINER, returns only ids of active gyms) lets the background
  worker enumerate gyms; it then processes each gym under that gym's RLS context.

## Tenant tables (Milestone 2)

### `members`
Gym customers. `member_code` is unique per gym (`uq_members_gym_id_member_code`) and is
generated from `gyms.member_seq` (`M00001`, …) with an atomic `UPDATE … RETURNING`, unless a
custom code is supplied. `email` is stored lower-case and unique per gym when present
(partial index `uq_members_gym_id_email`). A CHECK requires an email or a phone number.
`status` ∈ active/inactive/suspended (+ `status_reason`, `status_changed_at`); `notes` is
private staff data. Indexes: (gym_id, status), (gym_id, joined_on), (gym_id, full_name).
Delete behaviour: members are never hard-deleted by the API (deactivate instead); the gym FK
cascades.

### `member_photos`
One row per member (`member_id` PK, FK CASCADE), `gym_id` for RLS, `content_type`
(jpeg/png/webp, CHECK), `size_bytes`, `data` (bytea, ≤ 2 MB enforced by the API after
magic-byte sniffing). Stored in the database so tenant isolation covers files too.

### `membership_plans`
`name` unique per gym; `price NUMERIC(12,2) ≥ 0`; `currency` ISO 4217;
`duration_value > 0` + `duration_unit` ∈ days/weeks/months/years (API caps: 3650 days,
520 weeks, 120 months, 10 years); `grace_period_days` 0–90; optional `max_visits`,
`access_restrictions`; `benefits` JSONB array; `is_active`. Index (gym_id, is_active).

### `member_subscriptions`
A purchase of a plan for `[start_date, end_date]` (inclusive). The plan's name, duration,
grace period and price are **snapshotted** so later plan edits never change history.
Money: `price`, `discount_amount`, `final_amount` — NUMERIC(12,2) with CHECKs
`0 ≤ discount ≤ price` and `final_amount = price − discount_amount`.
`payment_status` defaults to `unpaid` (payments are a later milestone).
`renewed_from_id` (self FK, SET NULL) links renewals; cancellation is recorded in
`cancelled_at`, `cancelled_by_user_id`, `cancellation_reason`.
FKs to members and plans are `RESTRICT` (financial history must not disappear).

**No overlaps:** `ex_member_subscriptions_no_overlap` —
`EXCLUDE USING gist (member_id WITH =, daterange(start_date, end_date, '[]') WITH &&) WHERE (cancelled_at IS NULL)`.

**Effective status** (computed, not stored): cancelled → upcoming (start > today) →
active (today ≤ end) → grace (today ≤ end + grace days) → expired. "Today" is the gym's
local date (`gyms.timezone`).

**Expiry calculation:** `end = start + duration − 1 day`; months/years clamp to the end of
shorter months (31 Jan + 1 month → 28/29 Feb, so the period ends 27/28 Feb). Renewals start the
day after the previous end (or today if it already lapsed).

## Financial tables (Milestone 3)

All money columns are `NUMERIC(12,2)`. Foreign keys from financial rows to members, invoices,
subscriptions and payments are `RESTRICT`. See [PAYMENTS.md](PAYMENTS.md) for behaviour.

### `gym_billing_settings`
One row per gym (PK `gym_id`, created on first use with `INSERT … ON CONFLICT`). Business name
and address, `tax_id_label`/`tax_id`, `tax_label`, `tax_rate NUMERIC(5,2)` (0–100, default 0),
`invoice_prefix`/`receipt_prefix` (default `INV-`/`RCPT-`), `invoice_seq`/`receipt_seq`
counters (allocated atomically with `UPDATE … RETURNING`), `invoice_due_days` (0–365, default 7),
footer, bank details, `enabled_methods` JSONB (default cash + bank transfer),
`other_method_labels` JSONB, reminder switches and day windows (1–60).

### `invoices`
`invoice_number` unique per gym. Snapshots: member name/code/email/phone, business name/address,
tax ID label/value, tax label/rate. Amounts: `subtotal`, `discount_total`, `taxable_amount`,
`tax_amount`, `total`, `amount_paid` (net of refunds) with CHECKs
`taxable = subtotal − discount`, `total = taxable + tax`, `0 ≤ amount_paid ≤ total`,
`due_date ≥ issue_date`. `status` ∈ draft/issued/partially_paid/paid/cancelled (overdue is
derived). At most one non-cancelled invoice per subscription
(`uq_invoices_subscription_id_active`, partial). Indexes: (gym_id, status, due_date),
(gym_id, member_id).

### `invoice_items`
Line items (description, quantity > 0, unit price, discount, line total with a consistency
CHECK, optional service period). Insert/select only.

### `payments`
`method` ∈ cash/bank_transfer/esewa/khalti/other; `status` ∈ pending/completed/failed/
cancelled/refunded/partially_refunded; `amount > 0`; `0 ≤ refunded_amount ≤ amount`.
`reference` (bank reference, normalised; required for transfers), `method_label` (required for
`other`), `provider_reference` (eSewa transaction_uuid / Khalti pidx),
`provider_transaction_id`, `receipt_number`, `paid_at`, `failure_reason`, `idempotency_key`
(a replay must match the original invoice and amount), who recorded/verified it and when.
Partial unique indexes: `(gym_id, idempotency_key)`, `(gym_id, receipt_number)`,
`(gym_id, reference)` for live bank transfers (pending/completed/partially refunded), and
`(method, provider_reference)`. Indexes for status/date, member, invoice and creation time.

### `payment_proofs`
One per payment (bank-transfer evidence): content type (PDF/JPEG/PNG/WebP CHECK), size, bytea
data (≤ 5 MB, content-sniffed), uploader. Stored in PostgreSQL so RLS covers files.

### `payment_refunds`
Immutable refund rows: amount > 0, reason, optional reference, who/when. The parent payment's
`refunded_amount` and status are updated in the same transaction.

### `payment_gateway_events`
Append-only log of every provider interaction (initiate, return, verify, reconcile): event type,
outcome (completed, pending, failed, invalid_signature, amount_mismatch, already_final, …),
provider status and a sanitised payload. Never contains secrets.

### `notifications`
In-app and email notifications: `kind` (membership_expiring/expired, invoice_due_soon,
invoice_overdue, payment_failed), `channel` (in_app/email), `dedupe_key`, subject/body,
`status` (pending/sent/failed/skipped), `attempts`, `last_error`, related object, read time.
Unique `(gym_id, channel, dedupe_key)` makes reminder creation idempotent.

### `member_notification_preferences`
PK `member_id`: `email_reminders` consent flag, when it was recorded and by which staff user.

## Attendance tables (Milestone 4)

Timestamps are `timestamptz` stored in UTC; clients display them in `gyms.timezone`. See
[ATTENDANCE.md](ATTENDANCE.md) for the rules.

### `attendance_records`
One visit: `member_id` (RESTRICT), `subscription_id` (the subscription that allowed it, RESTRICT;
visit limits count against it), `status` ∈ checked_in/checked_out/auto_closed/voided, `method` ∈
qr/manual, `check_in_at`, `check_out_at`, `check_out_method` ∈ manual/auto, `duration_seconds`,
`qr_credential_id` (RESTRICT), `note` (manual check-in reason), who checked in/out, correction
(reason/at/by) and void (reason/at/by) fields.
CHECKs: check-out ≥ check-in, open visits have no check-out, checked-out visits have a time and
duration, voids have a reason, QR visits reference a credential, manual visits have a reason.
**`uq_attendance_records_open_visit`**: unique `(gym_id, member_id) WHERE status = 'checked_in'`,
so the database rejects a second concurrent check-in. Unique `qr_credential_id` (one visit per
code). Indexes: `(gym_id, check_in_at)`, `(gym_id, member_id, check_in_at)`, `(subscription_id)`.
RLS: select/insert/update for the gym; **no DELETE**.

### `attendance_events`
Append-only history of every change to a visit: `action` ∈ check_in/check_out/auto_close/
correct/void, actor, reason, `previous` and `changes` (JSONB). RLS: select/insert only.

### `attendance_qr_credentials`
`token_hash` (SHA-256, unique), `member_id`, `issued_to_user_id`, `created_at`, `expires_at`
(CHECK after creation), `consumed_at`/`consumed_by_user_id`, `revoked_at` (set when a newer code is
issued). Raw tokens are never stored. RLS: select/insert/update, plus DELETE only for never-used
credentials (`consumed_at IS NULL`), which the hourly job purges.

### `attendance_scan_attempts`
Append-only log of every scan: staff user, `outcome` (checked_in, invalid_qr, qr_expired,
qr_already_used, member_not_active, membership_not_valid, visit_limit_reached,
already_checked_in), member and visit when known. RLS: select/insert only.

### Changes to existing tables
* `gym_memberships.member_id` (FK members, CASCADE): set only for role `member`
  (CHECK `(role = 'member') = (member_id IS NOT NULL)`). Unique per gym.
* `staff_invitations`: role may also be `member`, with `member_id` (same CHECK). Member
  invitations are hidden from the staff invitation list.
* `member_subscriptions.max_visits`: visit allowance copied from the plan at sale (CHECK > 0 or
  NULL = unlimited). Backfilled from each subscription's plan by the migration.
* `notifications.kind` adds `check_in_denied` and `member_inactive`.
