from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.periods import DurationUnit
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.plan import MONEY

if TYPE_CHECKING:
    from app.models.member import Member
    from app.models.plan import MembershipPlan


class SubscriptionStatus(StrEnum):
    """Effective status, derived from dates (see `effective_status`)."""

    UPCOMING = "upcoming"
    ACTIVE = "active"
    GRACE = "grace"  # past the end date but within the plan's grace period
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    # Creating a subscription never marks it paid; payments arrive in Milestone 3.
    UNPAID = "unpaid"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    WAIVED = "waived"


_UNITS = ", ".join(f"'{u.value}'" for u in DurationUnit)
_PAYMENT = ", ".join(f"'{p.value}'" for p in PaymentStatus)


class MemberSubscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A member's purchase of a plan for a date range.

    Plan terms (name, duration, grace period, price) are copied at purchase time so that
    later plan edits never rewrite history. Overlapping active subscriptions for one member
    are rejected by an exclusion constraint (`ex_member_subscriptions_no_overlap`, created in
    migration 0002) in addition to the service-level check.
    """

    __tablename__ = "member_subscriptions"
    __table_args__ = (
        Index(
            "ix_member_subscriptions_gym_id_member_id_start_date",
            "gym_id",
            "member_id",
            "start_date",
        ),
        Index("ix_member_subscriptions_gym_id_end_date", "gym_id", "end_date"),
        CheckConstraint("end_date >= start_date", name="dates_ordered"),
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint(
            "discount_amount >= 0 AND discount_amount <= price", name="discount_within_price"
        ),
        CheckConstraint("final_amount = price - discount_amount", name="final_amount_consistent"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(f"duration_unit IN ({_UNITS})", name="duration_unit_valid"),
        CheckConstraint(f"payment_status IN ({_PAYMENT})", name="payment_status_valid"),
        CheckConstraint("grace_period_days BETWEEN 0 AND 90", name="grace_period_range"),
        CheckConstraint("max_visits IS NULL OR max_visits > 0", name="max_visits_positive"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    # RESTRICT: financial history must not disappear with a member or plan.
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("membership_plans.id", ondelete="RESTRICT"), index=True
    )
    plan_name: Mapped[str] = mapped_column(String(100))
    duration_value: Mapped[int]
    duration_unit: Mapped[str] = mapped_column(String(10))
    grace_period_days: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # Visit allowance for the whole period, copied from the plan at sale (None = unlimited).
    max_visits: Mapped[int | None]
    start_date: Mapped[date]
    end_date: Mapped[date]
    price: Mapped[Decimal] = mapped_column(MONEY)
    discount_amount: Mapped[Decimal] = mapped_column(
        MONEY, default=Decimal("0.00"), server_default=text("0")
    )
    final_amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    payment_status: Mapped[str] = mapped_column(
        String(20), default=PaymentStatus.UNPAID.value, server_default=PaymentStatus.UNPAID.value
    )
    renewed_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("member_subscriptions.id", ondelete="SET NULL")
    )
    cancelled_at: Mapped[datetime | None]
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    member: Mapped[Member] = relationship(lazy="raise")
    plan: Mapped[MembershipPlan] = relationship(lazy="raise")

    @property
    def grace_end_date(self) -> date:
        return self.end_date + timedelta(days=self.grace_period_days)

    def effective_status(self, today: date) -> SubscriptionStatus:
        if self.cancelled_at is not None:
            return SubscriptionStatus.CANCELLED
        if self.start_date > today:
            return SubscriptionStatus.UPCOMING
        if today <= self.end_date:
            return SubscriptionStatus.ACTIVE
        if today <= self.grace_end_date:
            return SubscriptionStatus.GRACE
        return SubscriptionStatus.EXPIRED
