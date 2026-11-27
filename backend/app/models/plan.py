from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.periods import DurationUnit
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.gym import Gym

MONEY = Numeric(12, 2)
_UNITS = ", ".join(f"'{u.value}'" for u in DurationUnit)


class MembershipPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A plan a gym sells (e.g. "Monthly", "Yearly"). Prices are NUMERIC, never floats."""

    __tablename__ = "membership_plans"
    __table_args__ = (
        UniqueConstraint("gym_id", "name"),
        Index("ix_membership_plans_gym_id_is_active", "gym_id", "is_active"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_not_blank"),
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint("duration_value > 0", name="duration_positive"),
        CheckConstraint(f"duration_unit IN ({_UNITS})", name="duration_unit_valid"),
        CheckConstraint("grace_period_days BETWEEN 0 AND 90", name="grace_period_range"),
        CheckConstraint("max_visits IS NULL OR max_visits > 0", name="max_visits_positive"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    duration_value: Mapped[int]
    duration_unit: Mapped[str] = mapped_column(String(10))
    grace_period_days: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    max_visits: Mapped[int | None]
    access_restrictions: Mapped[str | None] = mapped_column(String(500))
    benefits: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    gym: Mapped[Gym] = relationship(lazy="raise")
