# GymNexus AI — Implementation Plan

A multi-tenant gym management SaaS. One FastAPI backend serves a Next.js web dashboard and
a React Native (Expo) mobile app. Each milestone ships working, tested software before the
next one starts.

## Architecture (fixed)

| Layer | Technology | Introduced in |
|---|---|---|
| Web | Next.js 16 + TypeScript + Tailwind | M1 |
| Mobile | React Native + Expo + expo-router | M1 |
| Shared client | `packages/api-client` (typed contract + fetch client) | M1 |
| API | Python 3.12+ / FastAPI, Pydantic v2 | M1 |
| Database | PostgreSQL 17, SQLAlchemy 2 (async), Alembic, row-level security | M1 |
| Cache / rate limits | Redis | M1 |
| Background jobs | Celery (Redis broker) + Celery Beat | M3 (reminders, cleanup) |
| Vector search | Qdrant | M6 (AI receptionist RAG) |
| AI / ML | LLMs, RAG, LangGraph; scikit-learn / XGBoost | M6–M7 |

### Tenancy rules (apply to every milestone)

1. Every tenant table carries `gym_id`. A gym id from the client is only a *selector*:
   access is granted solely by the authenticated user's active `gym_memberships` row.
2. Gym-scoped endpoints live under `/api/v1/gyms/{gym_id}/...` and depend on
   `require_permission(...)`, which resolves the membership (404 if none), checks the role's
   permission (403 if missing) and sets the PostgreSQL RLS context for the transaction.
3. New tenant tables must get RLS policies in their migration (`gym_id = app_current_gym_id()`)
   and a cross-tenant test.
4. Every state-changing action writes an audit event in the same transaction.

## Milestones

### M1 — Authentication & gym onboarding ✅
Registration, Argon2id hashing, login/logout, JWT access + rotating refresh tokens with reuse
detection and revocation, owner onboarding (organization + gym + owner role), staff invitations
with role assignment and expiry, RBAC (owner/manager/receptionist/trainer), tenant-scoped
authorization + PostgreSQL RLS, rate limiting, audit log, web and mobile auth screens, tests.

### M2 — Member management & membership plans ✅
- Members: gym-scoped records with auto-generated (`M00001`…) or custom codes, contact and
  emergency details, joining date, status (active/inactive/suspended + reason), private notes,
  profile photo (content-sniffed, stored in PostgreSQL under RLS); search, filters, sorting,
  pagination and statistics.
- Membership plans: NUMERIC price, currency, duration in days/weeks/months/years, grace
  period, benefits, max visits, access restrictions, activation; monthly/quarterly/
  half-yearly/yearly templates plus custom durations; server-side quotes.
- Subscriptions: assign, renew (chained), cancel (with reason), history, expiry tracking
  (upcoming/active/grace/expired/cancelled in the gym's time zone), plan-term snapshots, no
  overlaps (service check + exclusion constraint), always created unpaid.
- RBAC: 11 new permissions; trainers get a redacted member view.
- Web dashboard and mobile screens for the above.
- Deferred: member self-service accounts and CSV import.

### M3 — Payments & financial management ✅
- Invoices generated on every sale: gym-specific numbering, member/business/tax snapshots,
  configurable tax, statuses incl. derived overdue, audited adjustments, PDF invoices/receipts.
- Payments: cash, bank transfer (pending → approve/reject, unique reference, proof upload),
  other (gym-defined labels), partial/multiple payments, overpayment prevention under row
  locks, idempotency keys, cancel pending, full/partial refunds; history is never deleted.
- Online: eSewa ePay v2 and Khalti KPG-2 adapters behind a gateway interface with server-side
  verification, signature checks, duplicate-safe processing, amount matching, reconciliation
  job and late-completion recovery. No webhooks (not offered by either provider).
- Financial dashboard: collected/net (today/week/month), outstanding, overdue, pending,
  refunds, method breakdown, daily/monthly series, top plans, CSV export.
- Celery worker (Redis broker): hourly reminders (expiring/expired memberships, due/overdue
  invoices, failed online payments) with dedupe, consent-based email and retries;
  online-payment reconciliation every 10 minutes.
- RLS on all new tables with no DELETE policy on financial tables; 9 new permissions.
- Web finance section, mobile payment features, shared client types and validators.
- Details: [PAYMENTS.md](PAYMENTS.md).

### M4 — QR attendance & check-in ✅
- Member-app access: staff invite a member by email; the login is linked to the member record
  (role `member`, permission `self:attendance`).
- Dynamic QR credentials: 256-bit random, hashed at rest, 45 s, single use (atomic consumption),
  newest code only, gym-scoped, rate limited; every scan logged.
- Eligibility from the existing subscription rules (active + grace allowed; upcoming, expired,
  cancelled refused; member status; visit limits snapshotted per subscription).
- Check-in/out with row locks and a one-open-visit unique index; auto-close of forgotten visits;
  manual check-in (reason), corrections and voids with full history and audit; CSV export.
- Analytics: daily/weekly/monthly, unique/repeat visitors, peak hours, weekdays, declining and
  inactive members. Staff alerts for refused check-ins and inactive members.
- Web: attendance dashboard, camera scanner (jsQR) with typed/manual fallbacks, history,
  record detail, analytics, member attendance profile, member-app invitations, member home.
- Mobile: member QR with auto-refresh and countdown, visit history; staff scanner (expo-camera)
  and current visitors.
- Details: [ATTENDANCE.md](ATTENDANCE.md).

### Later — Trainers & workout plans
Trainer assignments, workout plan templates, exercise library, member progress tracking.

### M5 — SaaS billing & administration
Organization subscriptions to GymNexus, plan limits (gyms, members, staff), usage metering,
multi-branch organizations (additional gyms per organization), ownership transfer,
platform-admin tooling, email verification and password reset.

### M6 — AI receptionist & chat/voice
RAG over gym knowledge (Qdrant), LangGraph agent with tool calls into tenant-scoped APIs
(bookings, plan info), strict tenant filters on retrieval, conversation logging with PII
redaction, voice channel.

### M7 — Predictive analytics
Churn prediction and attendance forecasting (scikit-learn / XGBoost), feature pipelines via
Celery, per-gym dashboards, model monitoring.
