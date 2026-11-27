# GymNexus AI — Mobile (Expo)

React Native + Expo (SDK 58) + TypeScript + expo-router. Talks to the same FastAPI
backend as the web app through the shared `@gymnexus/api-client` package
(`../packages/api-client`, linked as a `file:` dependency and bundled by Metro).

## What it does (Milestone 1)

- **Register** (name, email, password) and **sign in** — validated on the device with the
  same rules as the API, and server-side field errors are shown next to each field.
- **Protected home screen** — the signed-in user, their gym memberships (gym, role,
  permissions) or guidance when they don't belong to a gym yet; pull to refresh; sign out.
- **Session handling** — the access token lives in memory only; the refresh token is kept
  in the OS keystore via `expo-secure-store`. On launch the session is restored by
  rotating the refresh token. Refreshes are single-flight because refresh tokens are
  single-use (reusing one revokes the session). Being offline does not sign you out.
- Requests send `X-Client-Type: mobile`, so the API returns the refresh token in the
  response body instead of a browser cookie.

### Milestone 2 (members and plans)

- **Gym switcher** for staff who work at several gyms (choice remembered on the device).
- **Members:** list with debounced search, status filter, pull-to-refresh and "load more";
  details (contact fields hidden for roles without access), current membership and
  subscription history; register and edit forms using the shared validators.
- **Plans:** active plans with price, duration, grace period and benefits.
- **Assign plan:** choose plan, start date (`YYYY-MM-DD`) and discount; the expiry date and
  amount come from the server's quote before confirming. Subscriptions are created unpaid.
- Every action is shown only with the matching permission; the API enforces it regardless.
- Not on mobile (use the web dashboard): photos, plan editing, cancelling subscriptions.

Gym onboarding, staff invitations and other management screens live in the web app.

## Prerequisites

- Node.js 20.19+ (LTS recommended) and npm
- The backend running (see the root README), reachable from your device
- Expo Go on a phone, or an Android emulator / iOS simulator

## Configure

Copy `.env.example` to `.env` and set `EXPO_PUBLIC_API_URL`:

| Where the app runs            | `EXPO_PUBLIC_API_URL`              |
| ----------------------------- | ---------------------------------- |
| iOS simulator                 | `http://localhost:8000`            |
| Android emulator              | `http://10.0.2.2:8000`             |
| Physical phone (same Wi-Fi)   | `http://<your-computer-LAN-IP>:8000` |

For a physical phone, start the API listening on all interfaces
(`uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000`) and allow port 8000
through your firewall. Native apps don't need CORS entries. Restart Expo after editing
`.env` (values are inlined at bundle time).

## Run

Windows (PowerShell):

```powershell
cd mobile
npm install
Copy-Item .env.example .env   # then edit EXPO_PUBLIC_API_URL
npx expo start                # press "a" for Android, or scan the QR code with Expo Go
```

macOS / Linux:

```bash
cd mobile
npm install
cp .env.example .env          # then edit EXPO_PUBLIC_API_URL
npx expo start                # press "i" for iOS, "a" for Android, or scan the QR code
```

## Checks

```bash
npm run typecheck                                   # tsc --noEmit
npm run lint                                        # expo lint (eslint-config-expo)
npx expo-doctor                                     # Expo project health checks
npx expo export --platform android                 # production bundle in dist/ (git-ignored)
```

## Project layout

```
app/                     expo-router routes
  _layout.tsx            providers + protected route groups (Stack.Protected)
  (auth)/login.tsx       sign in
  (auth)/register.tsx    create account
  (app)/index.tsx        protected home
src/
  auth/session.ts        API client, token persistence, single-flight refresh
  auth/tokenStore.ts     in-memory access token + SecureStore refresh token
  auth/AuthProvider.tsx  auth state (loading/authenticated/unauthenticated/unreachable)
  components/            Button, TextField, ErrorBanner, Screen
  config.ts              EXPO_PUBLIC_API_URL
metro.config.js          watches ../packages/api-client so Metro can bundle it
```
