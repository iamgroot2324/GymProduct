# GymNexus AI — QR attendance and check-in (Milestone 4)

How members check in with a dynamic QR code, how staff scan it on web and mobile, how
eligibility is decided, and how attendance history, corrections and analytics work. Table
details are in [DATABASE.md](DATABASE.md); endpoints are summarised in the README.

## Architecture

```
member app (Expo)                      staff scanner (web camera / Expo camera / USB scanner)
  │ POST /gyms/{gym}/me/attendance-qr      │ decodes QR locally → text "gnx1.<token>"
  │ ← payload, expires_at (45 s)           │ POST /gyms/{gym}/attendance/scan {payload}
  │ shows QR, refreshes 8 s before expiry  ▼
  └──────────────────────────────▶  API: consume credential (atomic) → lock member →
                                       eligibility (subscription rules) → open-visit check →
                                       insert attendance_record (+ event, scan log) → result
```

* Members sign in to the app with their own login. Staff link a member record to a login by
  inviting the member's email (**Member app** card on the member page); the member accepts the
  link while signed in with that email. The login gets the `member` role, which only has
  `gym:read` and `self:attendance`.
* The server decides everything. Clients never decide eligibility; they only show the result.

## QR security design

| Threat | Defence |
|---|---|
| Personal data or permanent IDs in the code | The QR holds only `gnx1.` + 43 random characters (256-bit `secrets.token_urlsafe`). No member, gym or user identifiers. |
| Database leak exposes usable codes | Only the SHA-256 digest of the token is stored (`attendance_qr_credentials.token_hash`). |
| Screenshot or photo reused later | Codes expire after `ATTENDANCE_QR_TTL_SECONDS` (default 45, allowed 30–60). Issuing a new code revokes the member's previous unused code. |
| Replay (same code twice) | Consumption is one atomic `UPDATE … SET consumed_at = now() WHERE token_hash = … AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at > now() RETURNING id`. Under concurrency exactly one request wins; the rest get `qr_already_used`. A code is consumed even when the check-in is then refused, so it can never be retried. |
| Code from another gym | The lookup is limited to the scanning staff member's gym, which comes from their membership and is enforced again by RLS. A foreign code is simply `invalid_qr` and stays unused. |
| Duplicate check-ins (double scan, two desks) | The member row is locked (`SELECT … FOR UPDATE`) for the check-in, and a partial unique index allows only one open visit (`status = 'checked_in'`) per member per gym. |
| Guessing / brute force | 256-bit tokens make guessing infeasible. Scanning is rate limited per staff login (`RATE_LIMIT_QR_SCAN`, default 60/min). |
| Unlimited code generation | Issuing is rate limited per member login (`RATE_LIMIT_QR_ISSUE`, default 12/min). Only one code is live at a time: concurrent requests from the same member are serialised on the member row. Unused codes are purged hourly. |
| Unauthorised issuers | Only member-app logins (role `member` with a linked member) can issue codes. Staff accounts get `403 not_a_member_account`. |
| Trusting the QR content | The text is only a lookup key. Membership, status and limits are always read from the database. |

Every scan is recorded in `attendance_scan_attempts`, accepted or rejected, with the outcome. The
dashboard shows today's accepted and rejected scans.

## Membership eligibility

Eligibility reuses the Milestone 2 subscription rules (`MemberSubscription.effective_status`, in
the gym's local date):

| Situation | Result |
|---|---|
| Member status `suspended` / `inactive` | refused: `member_suspended` / `member_inactive` |
| A subscription is **active** today | allowed |
| A subscription is in its **grace period** (past the end date, within the plan's grace days) | allowed; the scanner shows "Grace period" |
| Only **upcoming** subscriptions | refused: `membership_not_started` (no early check-in) |
| Only **expired** subscriptions | refused: `membership_expired` |
| Only **cancelled** subscriptions | refused: `membership_cancelled` |
| No subscription | refused: `no_membership` |
| Visit limit used up | refused: `visit_limit_reached` |

* **Visit limits:** `member_subscriptions.max_visits` is copied from the plan when the plan is
  sold (existing subscriptions were backfilled by migration 0004). Editing a plan later does not
  change subscriptions already sold. Visits are counted per subscription and exclude voided visits.
* **Access restrictions:** the plan's free-text restrictions (e.g. "Weekdays 6–14 h") are shown to
  staff on the scan result. They are not enforced automatically, because they are free text.
* Refusals include the member's name, code and membership summary (never contact details), so
  staff can explain the reason. Suspended, inactive and expired members who try to check in raise
  an in-app staff alert (`check_in_denied`), at most one per member per day.

## Check-in, check-out and history

* **QR check-in:** `POST /attendance/scan`. **Manual check-in:** `POST /attendance/check-in` with
  `member_id` and a mandatory reason; the same eligibility rules apply.
* **Check-out:** `POST /attendance/{id}/check-out` or `POST /attendance/check-out` with
  `{member_id}`. Duration is stored in seconds. Checking out a closed visit returns
  `409 not_checked_in`.
* **Forgotten check-outs:** a visit still open after `ATTENDANCE_AUTO_CLOSE_HOURS` (default 12) is
  closed as `auto_closed` without inventing a check-out time. This happens on the member's next
  check-in and by the hourly worker job.
* **Corrections** (`PATCH /attendance/{id}`, reason required) change check-in/out times. The
  values before the change are kept in `attendance_events`, and an audit-log entry is written.
  Future times and check-out before check-in are rejected.
* **Voids** (`POST /attendance/{id}/void`, reason required) keep the record with status `voided`.
  Voided visits are excluded from history (unless requested), from visit limits and from
  analytics. Nothing is ever deleted: the API role has no DELETE policy on attendance tables.
* Every action is attributed: `checked_in_by_user_id`, `checked_out_by_user_id`, `corrected_by`,
  `voided_by`, and the event history. Manual check-in/out, corrections, voids and member-app
  access changes are audited.
* **History** (`GET /attendance`): search by member name or code, date range (gym-local dates),
  status, method, sort, pagination. **CSV** (`GET /attendance/export.csv`) applies the same
  filters, escapes formula-like cells (`= + - @`), and is served with `Cache-Control: no-store`.
* Times are stored in UTC and displayed in the gym's time zone by the clients.

## Analytics

`GET /attendance/analytics?date_from&date_to` (default: last 30 days, at most one year) returns:
- total visits, unique and repeat visitors, average visits per member, average stay;
- accepted and rejected scans;
- daily, weekly and monthly series;
- visits by hour of day and by ISO weekday (gym time zone);
- members with **declining** attendance: in the last 30 days, at most half the visits of the 30
  days before, with at least 4 earlier visits;
- members with a current membership and **no visit in 14 days**.

Each figure is a single aggregate query on indexed `(gym_id, check_in_at)` and
`(gym_id, member_id, check_in_at)`. These are descriptive figures only; predictions belong to a
later milestone. `GET /attendance/today` gives the dashboard's live figures, and
`GET /members/{id}/attendance/summary` gives the member profile: totals, last visit, average
stay and a 12-week trend.

## Notifications

* `check_in_denied`: in-app staff alert when a suspended, inactive or expired member tries to
  check in (deduplicated per member per day). It is written in the same transaction as the scan
  log and never delays or blocks the scan.
* `member_inactive`: created by the hourly reminder job for members with a current membership and
  no visit in 14 days. In-app only, never emailed, at most once per member per week.
* Members do not get a check-in confirmation message; the scanner shows the result to staff and
  member at the desk. Attendance never depends on email delivery.

## Permissions

| Permission | Owner | Manager | Receptionist | Trainer | Member (app) |
|---|:-:|:-:|:-:|:-:|:-:|
| `attendance:read` — current visitors, history, record detail, member attendance summary | ✓ | ✓ | ✓ | ✓ (names/codes only) | |
| `attendance:check_in` — scan, manual check-in/out, eligibility lookup | ✓ | ✓ | ✓ | | |
| `attendance:manage` — corrections, voids | ✓ | ✓ | | | |
| `attendance:reports` — analytics, CSV export | ✓ | ✓ | | | |
| `members:update` — invite a member to the app, remove app access | ✓ | ✓ | ✓ | | |
| `self:attendance` — own QR code, eligibility, visits | (no linked member) | | | | ✓ |

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ATTENDANCE_QR_TTL_SECONDS` | `45` | QR lifetime (30–60) |
| `ATTENDANCE_AUTO_CLOSE_HOURS` | `12` | auto-close open visits after this long (1–48) |
| `RATE_LIMIT_QR_ISSUE` | `12/minute` | per member login |
| `RATE_LIMIT_QR_SCAN` | `60/minute` | per staff login |

The worker runs `gymnexus.attendance_maintenance` hourly at :20 (auto-close and credential
cleanup). Attendance alerts are part of `gymnexus.run_reminders`.

## Using it

**Web (staff):** **Attendance** in the dashboard menu.
- **Today:** live figures, who is in the gym, check-out, 14-day trend.
- **Scan & check in:** press *Start camera* (the browser asks for permission once). Codes are
  decoded in the browser with jsQR. A code already submitted is never resent while it is still
  in view. If the camera is unavailable or denied, type or paste the code (works with USB
  scanners), or search the member and check them in manually with a reason.
- **History:** filters and CSV.
- **Record page:** check-out, correction and void, each with a confirmation step.
- **Analytics.**
- **Member page:** attendance summary, manual check-in/out, member-app invitation.

The web app allows camera access for its own origin only (`Permissions-Policy: camera=(self)`).
Browsers require HTTPS (or `localhost`) for camera access.

**Web (member):** members who sign in to the web app see their membership status and visits. A
member's own visit history leaves out staff-internal fields (which staff account acted, manual,
correction and void reasons, subscription id). The
QR code is shown in the mobile app.

**Mobile (member):**
- **My check-in code:** QR with a countdown. It refreshes 8 s before expiry and when the app
  returns to the foreground, and is hidden when you leave the screen. It also shows your
  eligibility.
- **My visits:** statistics and history.

**Mobile (staff):**
- **Scan check-in:** `expo-camera` barcode scanner, with a permission flow including "open
  settings" when denied. One request at a time; a code already sent is ignored. Shows the result
  card and offers check-out when the member is already in.
- **In the gym now:** current visitors with check-out.

## Testing

```bash
# Backend (from backend/)
pytest tests/integration/test_attendance.py tests/unit/test_attendance_rules.py tests/unit/test_rbac_rules.py
# Mobile pure logic (QR refresh timing, scan guard, error mapping) - Node's test runner
cd mobile && npm run test:logic
```

The integration tests cover:
- QR issue, single use, replay, expiry, supersession, invalid and forged codes, cross-gym codes;
- rate limits on issuing and scanning;
- eligibility: active, grace, expired, upcoming, cancelled, none, suspended, plus denial alerts;
- visit limits (snapshot, voids);
- duplicate and concurrent scans or check-ins (6 parallel requests produce exactly one visit);
- check-out rules and auto-close, including the worker job;
- corrections and voids with history and audit;
- history filters, LIKE escaping and CSV formula safety;
- analytics figures, member summaries and self-service endpoints;
- member-app invitations (email must match);
- the RBAC matrix, cross-tenant 404s, and RLS (no context, no DELETE, append-only events);
- staff-only inactive reminders.

The web browser test (Playwright + Edge) feeds a QR code issued by the API through Chromium's fake
camera. It covers decoding and check-in, no resubmission while the code stays in view, refusals,
manual check-in, today, history, correction, void, CSV, analytics, the member page, member and
trainer views, and the camera-denied flow.

## Known limitations

* Mobile camera scanning, QR display and refresh have **not been run on a device or emulator**
  (none available here). They are covered by type checks, lint, expo-doctor, an Android bundle
  export and unit tests of the pure logic.
* The web camera flow was tested with Chromium's fake camera, not a physical webcam.
* Members cannot sign up by themselves; staff send the invitation, and the member's record needs
  an email address. Someone who already has a staff login in the same gym cannot also get a
  member login there (one membership per user per gym).
* Plan access restrictions are free text and only displayed, not enforced.
* There is no capacity limit or zone/door control; one check-in per member at a time per gym.
* There is no offline scanning: the scanner needs the API to validate codes.
