"""Training restrictions used by the workout recommendation engine (Milestone 6, Stage 4).

Structured, non-diagnostic constraints a member's trainer/manager records (e.g. "no
plyometrics", "avoid shoulder exercises", "nothing above beginner"). They only ever remove
exercises from recommendations. One row per member; RLS confines rows to the current gym and
the API limits access to the member themselves (read) and authorized staff.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class MemberTrainingRestriction(TimestampMixin, Base):
    __tablename__ = "member_training_restrictions"
    __table_args__ = (
        CheckConstraint(
            "max_difficulty IS NULL OR max_difficulty IN ('beginner', 'intermediate', 'advanced')",
            name="max_difficulty_valid",
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gyms.id", ondelete="CASCADE"), primary_key=True
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), primary_key=True
    )
    avoid_categories: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    avoid_exercise_types: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    avoid_exercise_ids: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    max_difficulty: Mapped[str | None] = mapped_column(String(20))
    # Short staff note (e.g. "per physio, no overhead pressing"); never sent to any AI model.
    note: Mapped[str | None] = mapped_column(String(300))
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
