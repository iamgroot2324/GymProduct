from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.organization import Organization


class GymStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class Gym(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A tenant: every gym-scoped record carries this gym's id."""

    __tablename__ = "gyms"
    __table_args__ = (
        CheckConstraint("char_length(btrim(name)) > 0", name="name_not_blank"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "country_code IS NULL OR country_code ~ '^[A-Z]{2}$'", name="country_code_iso3166"
        ),
        CheckConstraint("status IN ('active', 'suspended')", name="status_valid"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    currency: Mapped[str] = mapped_column(String(3))
    country_code: Mapped[str | None] = mapped_column(String(2))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(320))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(
        String(20), default=GymStatus.ACTIVE.value, server_default=GymStatus.ACTIVE.value
    )

    # Last member number issued in this gym; incremented atomically (UPDATE ... RETURNING)
    # to generate member codes M00001, M00002, ... without races.
    member_seq: Mapped[int] = mapped_column(default=0, server_default=text("0"))

    organization: Mapped[Organization] = relationship(lazy="raise")
