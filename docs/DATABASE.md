# GymNexus AI — Database reference

PostgreSQL 17, managed with Alembic (`backend/alembic/versions`). Never edit an applied
migration; add a new revision. `alembic check` (run in CI/locally) must report no drift
between the SQLAlchemy models and the migrations.

| Revision | Contents |
|---|---|
| `0001_identity_tenancy` | users, organizations, gyms, gym_memberships, staff_invitations, auth_sessions, refresh_tokens, audit_logs, RLS helper functions and policies |
| `0002_members_plans_subs` | gyms.member_seq, members, member_photos, membership_plans, member_subscriptions, `btree_gist` no-overlap constraint, RLS policies |

## Roles and row-level security

* Migrations run as the schema owner (`gymnexus_owner`); the API connects as
  `gymnexus_app` (no superuser, no `BYPASSRLS`, not a table owner).
* Per transaction the API sets `app.current_user_id`, `app.current_gym_id` and (for invitation
  look-ups) `app.invitation_token_hash` with `set_config(..., true)`.
* Every tenant table has RLS enabled. Milestone 2 tables use one policy for all commands:
  `USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id())`.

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
