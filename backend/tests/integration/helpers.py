"""Helpers that drive the public API the way real clients do."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.services.email import OutgoingEmail
from tests.settings import APP_DATABASE_URL, OWNER_DATABASE_URL

API = "/api/v1"
PASSWORD = "Sup3r-Secret-Passw0rd"


def owner_engine() -> AsyncEngine:
    """Schema-owner connection (bypasses RLS) for test setup and assertions."""
    return create_async_engine(OWNER_DATABASE_URL, poolclass=NullPool)


def app_role_engine() -> AsyncEngine:
    """Least-privileged runtime role connection (subject to RLS)."""
    return create_async_engine(APP_DATABASE_URL, poolclass=NullPool)


async def db_execute(sql: str, **params: Any) -> None:
    engine = owner_engine()
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)
    await engine.dispose()


async def db_scalar(sql: str, **params: Any) -> Any:
    engine = owner_engine()
    async with engine.connect() as connection:
        value = await connection.scalar(text(sql), params)
    await engine.dispose()
    return value


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def error_code(response: Response) -> str:
    return str(response.json()["error"]["code"])


async def register(
    client: AsyncClient,
    *,
    email: str,
    name: str = "Test User",
    password: str = PASSWORD,
    client_type: str = "mobile",
) -> dict[str, Any]:
    """Register (mobile transport by default so tests don't share cookie state)."""
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": name, "email": email, "password": password},
        headers={"X-Client-Type": client_type},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def login(
    client: AsyncClient, *, email: str, password: str = PASSWORD, client_type: str = "mobile"
) -> Response:
    return await client.post(
        f"{API}/auth/login",
        json={"email": email, "password": password},
        headers={"X-Client-Type": client_type},
    )


def gym_payload(name: str = "Downtown Gym", **extra: Any) -> dict[str, Any]:
    return {"name": name, "currency": "NPR", "timezone": "Asia/Kathmandu", **extra}


async def onboard(
    client: AsyncClient, token: str, *, organization: str = "Acme Fitness", gym: str = "Acme Gym"
) -> dict[str, Any]:
    response = await client.post(
        f"{API}/onboarding",
        json={"organization_name": organization, "gym": gym_payload(gym)},
        headers=bearer(token),
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


@dataclass(frozen=True)
class Member:
    """A signed-in user together with their membership in a gym."""

    email: str
    user_id: str
    token: str
    refresh_token: str | None
    gym_id: str
    membership_id: str
    role: str


async def create_owner(client: AsyncClient, label: str) -> Member:
    email = f"owner.{label}@example.com"
    auth = await register(client, email=email, name=f"Owner {label.upper()}")
    data = await onboard(
        client, auth["access_token"], organization=f"Org {label}", gym=f"Gym {label}"
    )
    return Member(
        email=email,
        user_id=auth["user"]["id"],
        token=auth["access_token"],
        refresh_token=auth["refresh_token"],
        gym_id=data["gym"]["id"],
        membership_id=data["membership"]["id"],
        role="owner",
    )


def token_from_invite_url(invite_url: str) -> str:
    return parse_qs(urlparse(invite_url).query)["token"][0]


async def invite(
    client: AsyncClient, inviter_token: str, gym_id: str, *, email: str, role: str
) -> Response:
    return await client.post(
        f"{API}/gyms/{gym_id}/invitations",
        json={"email": email, "role": role},
        headers=bearer(inviter_token),
    )


async def add_staff(
    client: AsyncClient, inviter: Member, *, role: str, label: str | None = None
) -> Member:
    """Invite → register → accept, exactly like a new staff member would."""
    email = f"{label or role}.{inviter.gym_id[:8]}@example.com"
    created = await invite(client, inviter.token, inviter.gym_id, email=email, role=role)
    assert created.status_code == 201, created.text
    token = token_from_invite_url(created.json()["invite_url"])
    auth = await register(client, email=email, name=f"{role.title()} Person")
    accepted = await client.post(
        f"{API}/invitations/accept", json={"token": token}, headers=bearer(auth["access_token"])
    )
    assert accepted.status_code == 200, accepted.text
    return Member(
        email=email,
        user_id=auth["user"]["id"],
        token=auth["access_token"],
        refresh_token=auth["refresh_token"],
        gym_id=inviter.gym_id,
        membership_id=accepted.json()["membership"]["id"],
        role=role,
    )


class RecordingEmailSender:
    """Test double for the SMTP sender: records messages instead of delivering them."""

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    def send(self, message: OutgoingEmail) -> None:
        self.sent.append(message)


# --- Milestone 2 helpers ------------------------------------------------------------------


async def create_member(client: AsyncClient, actor: Member, **fields: Any) -> dict[str, Any]:
    payload = {"full_name": "Asha Gurung", "phone": "+977 9841000001", **fields}
    response = await client.post(
        f"{API}/gyms/{actor.gym_id}/members", json=payload, headers=bearer(actor.token)
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def create_plan(client: AsyncClient, actor: Member, **fields: Any) -> dict[str, Any]:
    payload = {
        "name": "Monthly",
        "price": "1500.00",
        "duration_value": 1,
        "duration_unit": "months",
        **fields,
    }
    response = await client.post(
        f"{API}/gyms/{actor.gym_id}/plans", json=payload, headers=bearer(actor.token)
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def assign(
    client: AsyncClient, actor: Member, member_id: str, plan_id: str, **fields: Any
) -> Response:
    return await client.post(
        f"{API}/gyms/{actor.gym_id}/members/{member_id}/subscriptions",
        json={"plan_id": plan_id, **fields},
        headers=bearer(actor.token),
    )


# --- Milestone 3 helpers ------------------------------------------------------------------


async def sell(
    client: AsyncClient,
    actor: Member,
    *,
    price: str = "1500.00",
    discount: str = "0.00",
    **member_fields: Any,
) -> dict[str, Any]:
    """Register a member, create a plan and sell it; returns member, subscription, invoice."""
    member = await create_member(client, actor, **member_fields)
    plan = await create_plan(client, actor, name=f"Plan {member['member_code']}", price=price)
    sub = await assign(client, actor, member["id"], plan["id"], discount_amount=discount)
    assert sub.status_code == 201, sub.text
    invoices = await client.get(
        f"{API}/gyms/{actor.gym_id}/invoices",
        params={"member_id": member["id"]},
        headers=bearer(actor.token),
    )
    assert invoices.status_code == 200, invoices.text
    return {"member": member, "subscription": sub.json(), "invoice": invoices.json()["items"][0]}


async def pay(
    client: AsyncClient,
    actor: Member,
    invoice_id: str,
    amount: str,
    method: str = "cash",
    **fields: Any,
) -> Response:
    return await client.post(
        f"{API}/gyms/{actor.gym_id}/invoices/{invoice_id}/payments",
        json={"method": method, "amount": amount, **fields},
        headers=bearer(actor.token),
    )


async def enable_methods(
    client: AsyncClient, actor: Member, methods: list[str], **extra: Any
) -> None:
    response = await client.patch(
        f"{API}/gyms/{actor.gym_id}/finance/settings",
        json={"enabled_methods": methods, **extra},
        headers=bearer(actor.token),
    )
    assert response.status_code == 200, response.text
