"""Member-provided nutrition preferences (Milestone 6, Stage 6).

Owned by the user who wrote them, like AI consents: RLS limits every operation to the same
gym AND user (migration 0010), so staff - including trainers and owners - can never read
them. They reach the AI Nutrition Assistant only with that user's personal-data consent.
Absent fields mean "unknown" (the assistant asks; it never assumes them).
"""

from __future__ import annotations

import uuid
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class DietaryPattern(StrEnum):
    OMNIVORE = "omnivore"
    VEGETARIAN = "vegetarian"
    VEGAN = "vegan"
    PESCATARIAN = "pescatarian"
    OTHER = "other"


class NutritionGoal(StrEnum):
    MUSCLE_BUILDING = "muscle_building"
    FAT_LOSS = "fat_loss"
    GENERAL_FITNESS = "general_fitness"


def _in(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in enum)


class AiNutritionProfile(TimestampMixin, Base):
    __tablename__ = "ai_nutrition_profiles"
    __table_args__ = (
        CheckConstraint(
            f"dietary_pattern IS NULL OR dietary_pattern IN ({_in(DietaryPattern)})",
            name="dietary_pattern_valid",
        ),
        CheckConstraint(f"goal IS NULL OR goal IN ({_in(NutritionGoal)})", name="goal_valid"),
        CheckConstraint(
            "meals_per_day IS NULL OR meals_per_day BETWEEN 1 AND 8", name="meals_per_day_range"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gyms.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    goal: Mapped[str | None] = mapped_column(String(20))
    dietary_pattern: Mapped[str | None] = mapped_column(String(20))
    # Free-text, member-reported lists (e.g. "halal", "peanuts", "mushrooms").
    restrictions: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    allergies: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    dislikes: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    meals_per_day: Mapped[int | None]
