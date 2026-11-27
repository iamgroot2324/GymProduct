# GymNexus AI — Web dashboard

Next.js 16 (App Router, Cache Components) + TypeScript + Tailwind CSS. Talks to the FastAPI
backend through the shared client in `../packages/api-client`.

```bash
npm install                     # also links ../packages/api-client
cp .env.example .env.local      # Windows: Copy-Item .env.example .env.local
npm run dev                     # http://localhost:3000
npm run typecheck && npm run lint && npm run build
```

## Screens

| Route | Access | Purpose |
|---|---|---|
| `/` | public | landing page |
| `/register`, `/login` | public | account creation / sign-in (with `?next=` support) |
| `/onboarding` | signed in | create organization + first gym (you become owner) |
| `/invite?token=…` | public, accept requires sign-in | preview and accept a staff invitation |
| `/dashboard` | gym member | overview, your role and permissions |
| `/dashboard/members` | `members:read` | statistics, search, filters, pagination |
| `/dashboard/members/new` | `members:create` | register a member |
| `/dashboard/members/[memberId]` | `members:read` (actions per permission) | profile, photo, edit, status, assign plan with expiry preview, renew/cancel, history |
| `/dashboard/plans` | `plans:read` (`plans:manage` to edit) | plan cards, create/edit with presets, activate/deactivate |
| `/dashboard/staff` | `staff:read` (invite/manage per role) | team, invitations |
| `/dashboard/settings` | `gym:update` | gym profile |
| `/dashboard/audit` | `audit:read` | audit log |

## Session handling

- The access token is kept **in memory only**; the refresh token is an **HttpOnly cookie**
  set by the API (scoped to `/api/v1/auth`), so JavaScript never sees it.
- On page load `AuthProvider` restores the session with `POST /auth/refresh`. Refreshes are
  single-flight per tab and serialized across tabs with the Web Locks API, because refresh
  tokens are single-use and reuse revokes the session.
- Route guards (`RequireAuth`, `RequireGym`) are a UX convenience; the API authorizes every
  request on its own.
- `NEXT_PUBLIC_API_URL` must use the same host name as the page (e.g. both `localhost`) so the
  browser sends the refresh cookie.
