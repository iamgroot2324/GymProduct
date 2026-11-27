from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The business that subscribes to GymNexus (future SaaS billing entity).

    An organization owns one or more gyms; tenant data is isolated per gym.
    """

    __tablename__ = "organizations"
    __table_args__ = (CheckConstraint("char_length(btrim(name)) > 0", name="name_not_blank"),)

    name: Mapped[str] = mapped_column(String(150))
    # One organization per owner account for now; the unique constraint also makes
    # concurrent duplicate onboarding requests impossible.
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), unique=True
    )

    # Many-to-one relationships tell the unit of work to INSERT parents first; lazy="raise"
    # forbids implicit lazy loads (which are not possible in async code anyway).
    owner: Mapped[User] = relationship(lazy="raise")
