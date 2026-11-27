# GymNexus AI

Multi-tenant gym management SaaS. Gyms register independently and manage their own data;
one secure FastAPI backend serves the Next.js web dashboard and the Expo mobile app.

**Status:** Milestone 1 (authentication & gym onboarding), Milestone 2 (member management,
membership plans and subscriptions), Milestone 3 (payments, invoices, refunds, eSewa/Khalti,
financial reports and reminders) and Milestone 4 (secure dynamic-QR attendance and check-in,
member app access, attendance history and analytics) are implemented and tested.
Database schema, RLS and money/date rules: [docs/DATABASE.md](docs/DATABASE.md).
Payments, gateways and reminders: [docs/PAYMENTS.md](docs/PAYMENTS.md).
QR attendance, check-in rules and analytics: [docs/ATTENDANCE.md](docs/ATTENDANCE.md).
See [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for the roadmap
(members, payments, attendance, trainers, AI receptionist, analytics, SaaS billing).

## Repository layout

```
backend/              FastAPI API (Python 3.12+), SQLAlchemy 2 async, Alembic, pytest
  app/core/           settings, security (Argon2id, JWT), RBAC, errors, rate limiting
  app/models/         SQLAlchemy models          app/schemas/   Pydantic request/response models
  app/services/       business logic             app/api/       routers + auth/tenant dependencies
  app/services/gateways/  eSewa + Khalti adapters  app/worker.py  Celery app (reminders, reconciliation, attendance)
  app/services/attendance*.py  QR credentials, eligibility, check-in/out, analytics
  alembic/            migrations (incl. PostgreSQL row-level-security policies)
  tests/              unit + integration tests (real PostgreSQL + Redis)
  scripts/smoke_test.py  end-to-end check against a running API
web/                  Next.js 16 + TypeScript + Tailwind dashboard
mobile/               React Native + Expo (expo-router) app
packages/api-client/  shared TypeScript API contract + client used by web and mobile
infra/postgres/init/  first-boot script: least-privileged app role + test database
docs/                 implementation plan, database and payments reference
docker-compose.yml    PostgreSQL 17, Redis 7.4, Mailpit (dev SMTP), migrate job, API, Celery worker
```

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Docker Desktop | recent | runs PostgreSQL, Redis and Mailpit |
| Python | 3.12+ (3.13 recommended) | backend |
| Node.js | 20.19+ (tested with 26.13 LTS) | web and mobile (Expo needs 20.19+) |

## Quick start

All commands start from the repository root. Windows commands are for **PowerShell**.

### 1. Configure environment

```powershell
# Windows
Copy-Item .env.example .env
```
```bash
# macOS / Linux
cp .env.example .env
```

Edit `.env` and replace every `change-me` value:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"   # JWT_SECRET_KEY
python -c "import secrets; print(secrets.token_hex(24))"       # database passwords (URL-safe)
```

The two PostgreSQL passwords appear twice — in `POSTGRES_PASSWORD` / `POSTGRES_APP_PASSWORD`
and inside `MIGRATION_DATABASE_URL` / `DATABASE_URL` — and must match.

### 2. Start infrastructure

```bash
docker compose up -d postgres redis mailpit
```

On first start, `infra/postgres/init/10-app-role-and-test-db.sh` creates the runtime role
`gymnexus_app` (not a superuser, no `BYPASSRLS`) and the `gymnexus_test` database.
Mailpit shows sent emails at <http://localhost:8025>.

### 3. Backend

```powershell
# Windows
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000
```
```bash
# macOS / Linux
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip && pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000
```

- Liveness: <http://localhost:8000/api/v1/health> · Readiness: <http://localhost:8000/api/v1/health/ready>
- Interactive API docs: <http://localhost:8000/api/v1/docs>

(On Windows you may instead activate the venv with `.\.venv\Scripts\Activate.ps1`; if the
execution policy blocks it, keep using the explicit `.venv\Scripts\...` paths above.)

### 4. Web dashboard

```powershell
# Windows
cd web
npm install
Copy-Item .env.example .env.local
npm run dev
```
```bash
# macOS / Linux
cd web
npm install
cp .env.example .env.local
npm run dev
```

Open <http://localhost:3000>. `npm install` links `packages/api-client` automatically.
Keep the API host name consistent with the page (`localhost` for both) so the browser treats
them as the same site and sends the refresh cookie.

### 5. Mobile app

See [mobile/README.md](mobile/README.md) (Expo; Android emulator, iOS simulator or Expo Go).

### Background jobs (reminders, payment reconciliation)

```powershell
# Windows (from backend/) - Celery needs the solo pool on Windows
.\.venv\Scripts\celery.exe -A app.worker worker --beat --pool=solo --loglevel=info
```
```bash
# macOS / Linux (from backend/, venv active)
celery -A app.worker worker --beat --loglevel=info
```

The worker uses Redis as its broker. In production run exactly one `celery -A app.worker beat`
and any number of workers. Reminders can also be triggered from the web app (Finance settings).

### Alternative: API in Docker

```bash
docker compose up -d --build     # postgres, redis, mailpit, migrate (one-shot), api on :8000, worker
```

### Verify a running system

```powershell
# Windows (from backend/)
.\.venv\Scripts\python.exe scripts\smoke_test.py --api http://127.0.0.1:8000 --mailpit http://127.0.0.1:8025
```
```bash
# macOS / Linux (from backend/, venv active)
python scripts/smoke_test.py --api http://127.0.0.1:8000 --mailpit http://127.0.0.1:8025
```

The smoke test registers two owners, onboards two gyms, invites and accepts a trainer
(checking email delivery in Mailpit), verifies RBAC and cross-tenant denial, refreshes a web
session via cookie and logs out. It creates uniquely named accounts — development only.

## Tests and quality checks

Integration tests use the real PostgreSQL and Redis from docker compose (the test database
must be named `*_test`; the suite refuses anything else because it truncates tables).

```powershell
# Windows (from backend/)
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe app tests alembic/env.py
.\.venv\Scripts\alembic.exe check          # models and migrations are in sync
```
```bash
# macOS / Linux (from backend/, venv active)
pytest && ruff check . && ruff format --check . && mypy app tests alembic/env.py && alembic check
```
```bash
# Web (from web/)
npm run typecheck && npm run lint && npm run build
```

Override test connections with `TEST_DATABASE_URL`, `TEST_MIGRATION_DATABASE_URL` and
`TEST_REDIS_URL` (defaults derive from `.env`, using database `gymnexus_test` and Redis db 15).

## Environment variables

Backend variables (root `.env`; real environment variables take precedence):

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` enables strict checks (secure cookies, no placeholder secrets, HSTS, fails if the DB role bypasses RLS) |
| `DATABASE_URL` | — (required) | `postgresql+asyncpg://` URL of the **runtime** role (`gymnexus_app`) |
| `MIGRATION_DATABASE_URL` | — | URL of the schema-owner role, used only by Alembic |
| `REDIS_URL` | `redis://localhost:6379/0` | rate limiting and the Celery broker |
| `JWT_SECRET_KEY` | — (required) | ≥ 32 random characters |
| `JWT_ISSUER` / `JWT_AUDIENCE` | `gymnexus-api` / `gymnexus-clients` | JWT claims, validated on every request |
| `ACCESS_TOKEN_TTL_MINUTES` | `15` | access-token lifetime |
| `REFRESH_TOKEN_TTL_DAYS` | `14` | refresh-token lifetime (each rotation issues a new one) |
| `SESSION_ABSOLUTE_TTL_DAYS` | `30` | hard limit for a session regardless of rotation |
| `REFRESH_COOKIE_SECURE` | `true` | must be `true` over HTTPS / in production |
| `REFRESH_COOKIE_SAMESITE` / `REFRESH_COOKIE_DOMAIN` | `lax` / empty | web refresh cookie attributes |
| `CORS_ORIGINS` | `http://localhost:3000` | comma-separated browser origins (no `*`) |
| `WEB_APP_URL` | `http://localhost:3000` | used to build invitation links |
| `INVITATION_TTL_HOURS` | `72` | invitation expiry |
| `RATE_LIMIT_ENABLED` and `RATE_LIMIT_*` | see `.env.example` | `<count>/<period>`, e.g. `10/minute`, `5/15minutes` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `SMTP_SSL`, `EMAIL_FROM` | email disabled when `SMTP_HOST` is empty | invitation emails |
| `ENABLE_API_DOCS`, `LOG_LEVEL` | `true`, `INFO` | Swagger UI, logging |
| `PUBLIC_API_URL` | `http://localhost:8000` | API base reachable by payers' browsers (payment return URLs) |
| `ESEWA_ENVIRONMENT`, `ESEWA_PRODUCT_CODE`, `ESEWA_SECRET_KEY` | `sandbox`, –, – | eSewa ePay v2; disabled while the secret is empty |
| `KHALTI_ENVIRONMENT`, `KHALTI_SECRET_KEY` | `sandbox`, – | Khalti KPG-2; disabled while the key is empty |
| `GATEWAY_TIMEOUT_SECONDS` | `15` | provider HTTP timeout |
| `ONLINE_PAYMENT_TIMEOUT_MINUTES` | `60` | when a checkout the provider has no record of becomes failed |
| `ATTENDANCE_QR_TTL_SECONDS` | `45` | check-in QR lifetime (30–60 s; single use) |
| `ATTENDANCE_AUTO_CLOSE_HOURS` | `12` | open visits older than this are closed as `auto_closed` |
| `RATE_LIMIT_QR_ISSUE` / `RATE_LIMIT_QR_SCAN` | `12/minute` / `60/minute` | QR issuing per member login / scanning per staff login |

SMTP settings are also used for reminder emails (only to members whose consent is recorded).

Docker compose also reads `POSTGRES_DB`, `POSTGRES_TEST_DB`, `POSTGRES_USER`,
`POSTGRES_PASSWORD`, `POSTGRES_APP_USER`, `POSTGRES_APP_PASSWORD`.
Web: `NEXT_PUBLIC_API_URL` (`web/.env.local`). Mobile: `EXPO_PUBLIC_API_URL` (`mobile/.env`).

## API (v1)

All endpoints are under `/api/v1`. Errors always use
`{"error": {"code", "message", "details", "request_id"}}`; clients branch on `code`.

| Method & path | Auth | Permission | Description |
|---|---|---|---|
| `GET /health` · `GET /health/ready` | – | – | liveness · readiness (database + Redis) |
| `POST /auth/register` | – | – | create account, returns tokens (rate limited) |
| `POST /auth/login` | – | – | sign in (rate limited per IP and per account) |
| `POST /auth/refresh` | refresh token | – | rotate tokens; reuse of an old token revokes the session |
| `POST /auth/logout` · `POST /auth/logout-all` | bearer | – | revoke this session · every session |
| `GET /auth/me` | bearer | – | user, gym memberships (role + permissions), owned organization |
| `POST /onboarding` | bearer | – | create organization + first gym; caller becomes owner |
| `GET /gyms` | bearer | – | gyms the caller belongs to |
| `GET /gyms/{gym_id}` · `PATCH /gyms/{gym_id}` | bearer | `gym:read` · `gym:update` | gym profile |
| `GET /gyms/{gym_id}/staff` | bearer | `staff:read` | team list (paginated) |
| `PATCH` · `DELETE /gyms/{gym_id}/staff/{membership_id}` | bearer | `staff:manage` | change role/suspend · remove (role hierarchy applies) |
| `POST` · `GET /gyms/{gym_id}/invitations` | bearer | `staff:invite` | invite (link returned once, emailed if SMTP configured) · list (`?status=`) |
| `POST /gyms/{gym_id}/invitations/{id}/revoke` | bearer | `staff:invite` | revoke a pending invitation |
| `POST /invitations/preview` | – | – | invitation details for a token (rate limited) |
| `POST /invitations/accept` | bearer | – | accept; signed-in email must match the invitation |
| `GET /gyms/{gym_id}/audit-logs` | bearer | `audit:read` | security/admin events, newest first |
| `GET /gyms/{gym_id}/members/stats` | bearer | `members:read` | totals, active/inactive/suspended, new this month, current/expired memberships, active subscriptions |
| `GET /gyms/{gym_id}/members` | bearer | `members:read` | list; `q` (name, code; email/phone only with `members:read_contact`), `status`, `joined_from`, `joined_to`, `membership` (active/expired/none), `sort`, `limit`, `offset` |
| `POST /gyms/{gym_id}/members` | bearer | `members:create` | register (code auto-generated or custom; `notes` needs `members:notes`) |
| `GET` · `PATCH /gyms/{gym_id}/members/{member_id}` | bearer | `members:read` · `members:update` | details (contact/notes redacted per role) · partial update |
| `POST /gyms/{gym_id}/members/{member_id}/status` | bearer | `members:manage_status` | `active` / `inactive` / `suspended` with optional reason |
| `PUT` · `GET` · `DELETE /gyms/{gym_id}/members/{member_id}/photo` | bearer | `members:update` · `members:read` · `members:update` | profile photo (multipart `file`; JPEG/PNG/WebP, max 2 MB, content-sniffed) |
| `GET` · `POST /gyms/{gym_id}/members/{member_id}/subscriptions` | bearer | `subscriptions:read` · `subscriptions:create` | history (newest first) · assign a plan (`plan_id`, `start_date`, `discount_amount`) |
| `GET /gyms/{gym_id}/plans/templates` | bearer | `plans:read` | presets: monthly, quarterly, half-yearly, yearly |
| `GET` · `POST /gyms/{gym_id}/plans` | bearer | `plans:read` · `plans:manage` | list (`q`, `is_active`, `duration_unit`, `sort`) · create |
| `GET` · `PATCH /gyms/{gym_id}/plans/{plan_id}` | bearer | `plans:read` · `plans:manage` | details · update (existing subscriptions keep their terms) |
| `POST /gyms/{gym_id}/plans/{plan_id}/activate` · `/deactivate` | bearer | `plans:manage` | inactive plans cannot be sold |
| `GET /gyms/{gym_id}/plans/{plan_id}/quote` | bearer | `plans:read` | expiry date, grace end and final amount for `start_date` / `discount_amount` |
| `GET /gyms/{gym_id}/subscriptions` | bearer | `subscriptions:read` | all subscriptions; `status` (upcoming/active/grace/expired/cancelled), `plan_id`, `expiring_within_days` |
| `GET /gyms/{gym_id}/subscriptions/{id}` | bearer | `subscriptions:read` | details |
| `POST /gyms/{gym_id}/subscriptions/{id}/renew` | bearer | `subscriptions:create` | new subscription after the current one (same plan by default) |
| `POST /gyms/{gym_id}/subscriptions/{id}/cancel` | bearer | `subscriptions:cancel` | cancel upcoming/current (`reason` required) |

### Payments, invoices and finance (Milestone 3)

All under `/gyms/{gym_id}` unless noted. Full behaviour: [docs/PAYMENTS.md](docs/PAYMENTS.md).

| Method & path | Permission | Description |
|---|---|---|
| `GET /invoices` | `invoices:read` | list; `status` (incl. `overdue`), `member_id`, `q`, `date_from`, `date_to`, `outstanding` |
| `GET /invoices/{id}` · `GET /invoices/{id}/pdf` · `GET /invoices/{id}/payments` | `invoices:read` | details with items · PDF (`?download=true`) · payments |
| `PATCH /invoices/{id}` · `POST /invoices/{id}/cancel` | `invoices:manage` | due date/notes · cancel (reason; refused while money is attached) |
| `POST /invoices/from-subscription/{subscription_id}` | `invoices:manage` | invoice a subscription sold before M3 |
| `POST /invoices/{id}/payments` | `payments:record` | cash / bank_transfer / other; partial allowed; `idempotency_key` or `Idempotency-Key` header |
| `POST /invoices/{id}/online-payments` | `payments:record` | start eSewa/Khalti checkout (payment stays pending until verified) |
| `GET /payments` · `GET /payments/{id}` | `payments:read` | list (`status`, `method`, `member_id`, `invoice_id`, `q`, dates) · details with refunds |
| `POST /payments/{id}/approve` · `/reject` | `payments:verify` | pending bank transfers (reject needs a reason) |
| `POST /payments/{id}/cancel` | `payments:record` | cancel a pending manual payment (reason) |
| `POST /payments/{id}/verify` | `payments:record` | re-check an online payment with the provider (read-only query of the truth) |
| `POST /payments/{id}/refunds` | `payments:refund` | full or partial refund with reason |
| `PUT` · `GET /payments/{id}/proof` | `payments:record` · `payments:read` | transfer proof (PDF/JPEG/PNG/WebP, max 5 MB) |
| `GET /payments/{id}/receipt.pdf` | `payments:read` | receipt PDF for completed payments |
| `GET /payments/esewa/return` · `GET /payments/khalti/return` (no gym prefix) | – | provider redirects; verified server-side, then 303 to the web result page |
| `GET` · `PATCH /finance/settings` | `payments:read` · `finance:settings` | tax, numbering, methods, bank details, reminders |
| `GET /finance/gateways` | `payments:read` | eSewa/Khalti configured / environment / enabled (never secrets) |
| `GET /finance/summary` · `/finance/revenue` · `/finance/export.csv` | `finance:read` | dashboard figures · daily/monthly series · CSV |
| `POST /reminders/run` | `finance:settings` | run this gym's reminders now |
| `GET /notifications` · `POST /notifications/{id}/read` | `notifications:read` | in-app/email notification history |
| `GET` · `PUT /members/{id}/notification-preferences` | `members:read` · `members:update` | record email-reminder consent |

### Attendance (Milestone 4)

All under `/gyms/{gym_id}`. Full behaviour: [docs/ATTENDANCE.md](docs/ATTENDANCE.md).

| Method & path | Permission | Description |
|---|---|---|
| `POST /attendance/scan` | `attendance:check_in` | validate + consume a member QR (`{payload}`) and check in; refusals: `invalid_qr` 422, `qr_expired`/`qr_already_used` 410, eligibility codes 409 |
| `POST /attendance/check-in` | `attendance:check_in` | manual check-in (`member_id`, mandatory `reason`), same eligibility rules |
| `POST /attendance/{id}/check-out` · `POST /attendance/check-out` | `attendance:check_in` | check out a visit / a member's open visit |
| `GET /attendance/current` · `GET /attendance/today` | `attendance:read` | who is in the gym · today's visits, unique visitors, scans accepted/rejected |
| `GET /attendance` · `GET /attendance/{id}` | `attendance:read` | history (`q`, `member_id`, `status`, `method`, `date_from`, `date_to`, `include_voided`, `sort`) · one visit with its change history |
| `PATCH /attendance/{id}` · `POST /attendance/{id}/void` | `attendance:manage` | correct times / void (reason required; history kept, audited) |
| `GET /attendance/export.csv` · `GET /attendance/analytics` | `attendance:reports` | CSV with the history filters · trends, peak hours, weekdays, declining/inactive members |
| `GET /members/{id}/attendance/summary` | `attendance:read` | totals, last visit, 12-week trend |
| `GET /members/{id}/eligibility` | `attendance:check_in` | would the member be allowed in now? |
| `GET` · `POST` · `DELETE /members/{id}/app-access` | `members:read` · `members:update` | member-app login status · invite by the member's email · remove access |
| `POST /me/attendance-qr` · `GET /me/eligibility` · `GET /me/attendance` · `GET /me/attendance/summary` | `self:attendance` (member logins) | own QR code (45 s, single use) · eligibility · visits · statistics |

**Money** is exchanged as decimal strings with 2 places (`"1499.99"`) and stored as
`NUMERIC(12,2)`; it is never a float. Subscriptions start `unpaid`; their payment status
follows their invoice (`partially_paid`, `paid`).

**Token transport.** Send `X-Client-Type: mobile` to receive the refresh token in the JSON
body (store it in the device keystore). Web clients (default) get it as an HttpOnly cookie
scoped to `/api/v1/auth` and should keep the access token in memory only.

### Roles and permissions

| Permission | Owner | Manager | Receptionist | Trainer |
|---|:-:|:-:|:-:|:-:|
| `gym:read` | ✓ | ✓ | ✓ | ✓ |
| `gym:update` | ✓ | ✓ | | |
| `staff:read` | ✓ | ✓ | ✓ | |
| `staff:invite` / `staff:manage` | ✓ | ✓ | | |
| `audit:read` | ✓ | ✓ | | |
| `members:read` | ✓ | ✓ | ✓ | ✓ (limited view) |
| `members:read_contact` (email, phone, address) | ✓ | ✓ | ✓ | |
| `members:create` / `members:update` | ✓ | ✓ | ✓ | |
| `members:manage_status` / `members:notes` | ✓ | ✓ | | |
| `plans:read` | ✓ | ✓ | ✓ | ✓ |
| `plans:manage` | ✓ | ✓ | | |
| `subscriptions:read` / `subscriptions:create` | ✓ | ✓ | ✓ | |
| `subscriptions:cancel` | ✓ | ✓ | | |
| `payments:read` / `payments:record` / `invoices:read` / `notifications:read` | ✓ | ✓ | ✓ | |
| `payments:verify` / `payments:refund` / `invoices:manage` | ✓ | ✓ | | |
| `finance:read` / `finance:settings` | ✓ | ✓ | | |
| `attendance:read` | ✓ | ✓ | ✓ | ✓ |
| `attendance:check_in` | ✓ | ✓ | ✓ | |
| `attendance:manage` / `attendance:reports` | ✓ | ✓ | | |

Member-app logins (role `member`, linked to a member record by invitation) have only `gym:read`
and `self:attendance`: their own QR code, eligibility and visits.

Owners can invite/manage managers, receptionists and trainers; managers can invite/manage
receptionists and trainers. Nobody can change their own role, and owners cannot be modified
through staff endpoints. Trainers see members' names, codes, status, age/gender, emergency
contact and whether the membership is current — never contact details, notes or amounts, and
they cannot search by email or phone. The `member` role (customer self-service) is reserved.

## Security model

- **Passwords:** Argon2id (argon2-cffi), hashed in a worker thread; login timing and messages
  are identical for unknown emails and wrong passwords. Policy: 10–128 chars, a letter and a digit.
- **Tokens:** 15-minute HS256 access JWTs carrying only user id and session id (issuer,
  audience, type and expiry validated). Refresh tokens are 256-bit random values stored as
  SHA-256 digests, single-use (rotation), with reuse detection that revokes the whole session,
  and an absolute session lifetime. Every request re-checks the session, so logout is immediate.
- **Tenant isolation, layer 1:** the `gym_id` in a URL is only a selector. Access requires the
  caller's active membership row (otherwise **404**, so other gyms cannot be probed); the role's
  permissions decide the rest (**403**). Record ids are always looked up within the resolved gym.
- **Tenant isolation, layer 2:** PostgreSQL row-level security on all tenant tables. The API
  connects as `gymnexus_app` (no superuser, no `BYPASSRLS`, not the table owner) and sets
  transaction-local `app.current_user_id` / `app.current_gym_id`; the audit log is append-only.
  The API warns at startup (and refuses to start in production) if its role could bypass RLS.
- **Abuse controls:** Redis rate limits on register, login (per IP and per account), refresh,
  invitation lookup and creation; identifiers are hashed before use as Redis keys.
- **Audit log:** registrations, logins (incl. failures), logouts, token reuse, onboarding, gym
  updates and every staff/invitation change, written in the same transaction as the change.
- **Privacy:** no secrets or submitted values in error messages or logs (emails are masked in
  logs); the audit API omits IP addresses and user agents.
- **HTTP:** explicit CORS origins with credentials, security headers on API and web responses,
  `Cache-Control: no-store` on API responses, `Referrer-Policy: no-referrer` on web pages
  (invitation links carry a token).

## Troubleshooting

- **Slow or failing connections on Windows:** use `127.0.0.1` rather than `localhost` in
  `DATABASE_URL`/`REDIS_URL`; Docker publishes IPv4 only and `localhost` may resolve to IPv6 first.
- **Web app shows you as signed out after login:** open the web app and API on the same host
  name (both `localhost`, or both `127.0.0.1` with `NEXT_PUBLIC_API_URL` and `CORS_ORIGINS` updated).
- **Changed database passwords in `.env`:** the init script only runs on an empty volume.
  Recreate it with `docker compose down -v` (deletes local data), then `docker compose up -d`.
- **Using your own PostgreSQL instead of Docker:** as a superuser, create the roles and
  privileges that the init script creates (see `infra/postgres/init/10-app-role-and-test-db.sh`)
  for both databases, then run the migrations as the owner role.

## Known limitations / next steps

- No email verification or password reset yet (planned with SaaS administration, M5).
- One organization per owner account and one gym per organization at onboarding; adding
  branches to an organization is planned (M5).
- Expired sessions, refresh tokens and invitations are not purged yet (the Celery worker now
  exists; a cleanup task is still to be added).
- Rate limiting fails open if Redis is unavailable (readiness reports it).
- Web route protection is client-side UX; all authorization is enforced by the API.
- Payments: no credit balances (overpayment is refused); eSewa/Khalti refunds must be made in
  the provider dashboards and then recorded; no provider webhooks (neither offers them for these
  products), so reconciliation polls every 10 minutes.
- Khalti has only been tested against a simulated provider (no sandbox key available); see
  [docs/PAYMENTS.md](docs/PAYMENTS.md) for how to obtain one.
- PDFs use built-in Latin-1 fonts; non-Latin characters (e.g. Devanagari names) print as `?`.
- Member search uses `ILIKE` with B-tree indexes; very large gyms may want trigram indexes.
- Member photos are stored in PostgreSQL (max 2 MB each); move to object storage if volumes grow.
- Mobile: no photo upload/display, no plan management or subscription cancellation (web only),
  dates are typed as `YYYY-MM-DD`; the mobile app has not been run on a physical device.
- Expiry tracking is computed on read; reminders run hourly via the Celery worker.
- Attendance: mobile camera scanning and QR display have not been run on a physical device or
  emulator (none available); the web scanner was tested with Chromium's fake camera. Plan access
  restrictions are displayed, not enforced; no capacity limits or offline scanning. Members are
  invited by staff (no self sign-up) and need an email address on their member record.
