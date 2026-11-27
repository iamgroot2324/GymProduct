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

### M1 — Authentication & gym onboarding ✅ (this delivery)
Registration, Argon2id hashing, login/logout, JWT access + rotating refresh tokens with reuse
detection and revocation, owner onboarding (organization + gym + owner role), staff invitations
with role assignment and expiry, RBAC (owner/manager/receptionist/trainer), tenant-scoped
authorization + PostgreSQL RLS, rate limiting, audit log, web and mobile auth screens, tests.

### M2 — Member management & membership plans
- `members` (gym customers) with profile, emergency contact, consent flags; optional link to a
  user account with the `member` role for the mobile app.
- Membership plans (duration, price, currency, freeze rules) and subscriptions (start/end,
  status, renewal).
- Member self-registration via invitation/QR; member mobile home (plan status, gym info).
- Search/pagination, CSV import, soft deletion with retention policy (privacy).

### M3 — Payments & attendance
- Payments: cash, bank transfer (manual reconciliation with receipt upload) and online
  gateway integration behind a provider interface; invoices/receipts; idempotency keys.
- Attendance: check-in by QR/receptionist, capacity, history; Celery jobs for renewal
  reminders and expired-session/token cleanup.

### M4 — Trainers & workout plans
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
