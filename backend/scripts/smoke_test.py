"""End-to-end smoke test against a RUNNING GymNexus API.

It walks through Milestone 1 exactly as clients do: two owners register and onboard,
owner A logs in again, reads protected data, invites a trainer (verifying email delivery
through Mailpit when available), the trainer accepts, and owner B is denied access to
everything in gym A. It also checks web cookie refresh rotation and logout.

It creates real (uniquely named) accounts, so point it at a development environment only.

    python scripts/smoke_test.py --api http://127.0.0.1:8000 --mailpit http://127.0.0.1:8025
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

PASSWORD = "Smoke-Test-Passw0rd"  # noqa: S105 - throwaway password for disposable test accounts


class SmokeTestFailure(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeTestFailure(message)
    print(f"  ok  {message}")


def expect(response: httpx.Response, status: int, what: str) -> dict[str, Any]:
    if response.status_code != status:
        raise SmokeTestFailure(
            f"{what}: expected {status}, got {response.status_code}: {response.text}"
        )
    print(f"  ok  {what} -> {status}")
    return response.json() if response.content else {}


def run(api: str, mailpit: str | None) -> None:
    base = f"{api.rstrip('/')}/api/v1"
    run_id = uuid.uuid4().hex[:8]
    owner_a_email = f"owner.a.{run_id}@example.com"
    owner_b_email = f"owner.b.{run_id}@example.com"
    trainer_email = f"trainer.{run_id}@example.com"
    mobile = {"X-Client-Type": "mobile"}

    with httpx.Client(timeout=15) as web, httpx.Client(timeout=15) as http:
        print("Health")
        expect(http.get(f"{base}/health"), 200, "liveness")
        ready = expect(http.get(f"{base}/health/ready"), 200, "readiness")
        check(
            ready["checks"] == {"database": "ok", "redis": "ok"}, "database and redis are reachable"
        )

        print("Owner A: register (web), onboard, log in again, read protected data")
        registered = expect(
            web.post(
                f"{base}/auth/register",
                json={"full_name": "Owner A", "email": owner_a_email, "password": PASSWORD},
            ),
            201,
            "register owner A",
        )
        check(registered["refresh_token"] is None, "web refresh token is not exposed to JavaScript")
        check("gymnexus_refresh" in web.cookies, "HttpOnly refresh cookie was set")
        auth_a = {"Authorization": f"Bearer {registered['access_token']}"}
        onboarded = expect(
            web.post(
                f"{base}/onboarding",
                json={
                    "organization_name": f"Smoke Org A {run_id}",
                    "gym": {
                        "name": f"Smoke Gym A {run_id}",
                        "currency": "NPR",
                        "timezone": "Asia/Kathmandu",
                    },
                },
                headers=auth_a,
            ),
            201,
            "onboard organization + gym A",
        )
        gym_a = onboarded["gym"]["id"]
        check(onboarded["membership"]["role"] == "owner", "registering user became the gym owner")

        login_a = expect(
            http.post(
                f"{base}/auth/login",
                json={"email": owner_a_email, "password": PASSWORD},
                headers=mobile,
            ),
            200,
            "owner A logs in (mobile)",
        )
        auth_a = {"Authorization": f"Bearer {login_a['access_token']}"}
        me = expect(http.get(f"{base}/auth/me", headers=auth_a), 200, "GET /auth/me")
        check([m["gym"]["id"] for m in me["memberships"]] == [gym_a], "membership lists gym A only")
        expect(http.get(f"{base}/gyms/{gym_a}", headers=auth_a), 200, "read gym A")
        expect(http.get(f"{base}/gyms/{gym_a}/staff", headers=auth_a), 200, "list gym A staff")

        print("Owner A invites a trainer; trainer accepts")
        created = expect(
            http.post(
                f"{base}/gyms/{gym_a}/invitations",
                json={"email": trainer_email, "role": "trainer"},
                headers=auth_a,
            ),
            201,
            "invite trainer",
        )
        print(f"      email_delivery = {created['email_delivery']}")
        token = parse_qs(urlparse(created["invite_url"]).query)["token"][0]
        if mailpit and created["email_delivery"] == "queued":
            found = False
            for _ in range(20):
                search = httpx.get(
                    f"{mailpit.rstrip('/')}/api/v1/search", params={"query": f"to:{trainer_email}"}
                )
                if search.status_code == 200 and search.json().get("messages_count", 0) > 0:
                    found = True
                    break
                time.sleep(0.5)
            check(found, "invitation email arrived in Mailpit")
        trainer = expect(
            http.post(
                f"{base}/auth/register",
                json={"full_name": "Trainer T", "email": trainer_email, "password": PASSWORD},
                headers=mobile,
            ),
            201,
            "register trainer",
        )
        auth_t = {"Authorization": f"Bearer {trainer['access_token']}"}
        accepted = expect(
            http.post(f"{base}/invitations/accept", json={"token": token}, headers=auth_t),
            200,
            "trainer accepts invitation",
        )
        check(accepted["membership"]["role"] == "trainer", "trainer role assigned")
        expect(http.get(f"{base}/gyms/{gym_a}", headers=auth_t), 200, "trainer reads gym A")
        expect(
            http.get(f"{base}/gyms/{gym_a}/staff", headers=auth_t),
            403,
            "trainer cannot list staff (RBAC)",
        )

        print("Owner B cannot access gym A")
        b = expect(
            http.post(
                f"{base}/auth/register",
                json={"full_name": "Owner B", "email": owner_b_email, "password": PASSWORD},
                headers=mobile,
            ),
            201,
            "register owner B",
        )
        auth_b = {"Authorization": f"Bearer {b['access_token']}"}
        expect(
            http.post(
                f"{base}/onboarding",
                json={
                    "organization_name": f"Smoke Org B {run_id}",
                    "gym": {"name": "Smoke Gym B", "currency": "USD"},
                },
                headers=auth_b,
            ),
            201,
            "onboard gym B",
        )
        for label, response in {
            "read gym A": http.get(f"{base}/gyms/{gym_a}", headers=auth_b),
            "update gym A": http.patch(
                f"{base}/gyms/{gym_a}", json={"name": "Hijacked"}, headers=auth_b
            ),
            "list gym A staff": http.get(f"{base}/gyms/{gym_a}/staff", headers=auth_b),
            "list gym A invitations": http.get(f"{base}/gyms/{gym_a}/invitations", headers=auth_b),
            "invite into gym A": http.post(
                f"{base}/gyms/{gym_a}/invitations",
                json={"email": "spy@example.com", "role": "manager"},
                headers=auth_b,
            ),
            "read gym A audit log": http.get(f"{base}/gyms/{gym_a}/audit-logs", headers=auth_b),
        }.items():
            expect(response, 404, f"owner B: {label}")

        print("Web session: cookie refresh rotation and logout")
        refreshed = expect(web.post(f"{base}/auth/refresh"), 200, "refresh via HttpOnly cookie")
        web_auth = {"Authorization": f"Bearer {refreshed['access_token']}"}
        expect(web.post(f"{base}/auth/logout", headers=web_auth), 204, "logout")
        expect(
            web.get(f"{base}/auth/me", headers=web_auth), 401, "access token rejected after logout"
        )
    print("\nSMOKE TEST PASSED")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="API base URL")
    parser.add_argument(
        "--mailpit", default=None, help="Mailpit URL to verify invitation email delivery"
    )
    args = parser.parse_args()
    try:
        run(args.api, args.mailpit)
    except (SmokeTestFailure, httpx.HTTPError) as exc:
        print(f"\nSMOKE TEST FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
