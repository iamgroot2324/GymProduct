"""Exercise library schemas (Milestone 5, stage 3)."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, StringConstraints, field_validator, model_validator

from app.models import Difficulty, ExerciseCategory, ExerciseType
from app.schemas.common import RequestSchema, ResponseSchema

MAX_URL = 500


def validate_media_url(value: str) -> str:
    """Only public https URLs: no credentials, no IP-literal or local hosts, no control
    characters. The URL is shown as a link/embed, never fetched by the server."""
    if len(value) > MAX_URL:
        raise ValueError(f"must be at most {MAX_URL} characters")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("must not contain spaces or control characters")
    parts = urlsplit(value)
    if parts.scheme != "https":
        raise ValueError("must be an https:// URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not contain credentials")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        raise ValueError("must have a public host name")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ValueError("must use a host name, not an IP address")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("must use a public host name")
    return value


MediaUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=12), AfterValidator(validate_media_url)
]
ExerciseName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)
]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Step = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Reps = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[1-9][0-9]{0,2}(-[1-9][0-9]{0,2})?$")
]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


def _tags(values: list[str] | None) -> list[str] | None:
    """Lower-case, single-spaced, de-duplicated (equipment/muscle filters match exactly)."""
    if values is None:
        return None
    seen: dict[str, None] = {}
    for value in values:
        seen.setdefault(" ".join(value.lower().split()), None)
    return list(seen)


def _single_line(value: str | None) -> str | None:
    if value is None:
        return None
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("must be a single line without control characters")
    return " ".join(value.split())


class _ExerciseFields(RequestSchema):
    description: Description | None = None
    target_muscles: list[Tag] | None = Field(default=None, max_length=15)
    equipment: list[Tag] | None = Field(default=None, max_length=10)
    instructions: list[Step] | None = Field(default=None, max_length=20)
    default_sets: int | None = Field(default=None, ge=1, le=20)
    default_reps: Reps | None = Field(default=None, description='e.g. "10" or "8-12"')
    default_rest_seconds: int | None = Field(default=None, ge=0, le=900)
    default_duration_seconds: int | None = Field(default=None, ge=1, le=14400)
    media_url: MediaUrl | None = Field(default=None, description="Public https image/video link.")

    @field_validator("target_muscles", "equipment")
    @classmethod
    def _normalise_tags(cls, value: list[str] | None) -> list[str] | None:
        return _tags(value)

    @model_validator(mode="after")
    def _reps_range(self) -> _ExerciseFields:
        if self.default_reps and "-" in self.default_reps:
            low, high = (int(x) for x in self.default_reps.split("-"))
            if high <= low:
                raise ValueError("default_reps range must be low-high, e.g. 8-12")
        return self


class ExerciseCreate(_ExerciseFields):
    name: ExerciseName
    category: ExerciseCategory = Field(description="Muscle group.")
    exercise_type: ExerciseType
    difficulty: Difficulty

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _single_line(value) or value


class ExerciseUpdate(_ExerciseFields):
    """Partial update: only fields present change; null clears optional fields."""

    name: ExerciseName | None = None
    category: ExerciseCategory | None = None
    exercise_type: ExerciseType | None = None
    difficulty: Difficulty | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return _single_line(value)


class ExerciseOut(ResponseSchema):
    id: uuid.UUID
    source: Literal["system", "gym"] = Field(description="system = shared, read-only.")
    name: str
    description: str | None
    category: ExerciseCategory
    target_muscles: list[str]
    equipment: list[str]
    exercise_type: ExerciseType
    difficulty: Difficulty
    instructions: list[str]
    default_sets: int | None
    default_reps: str | None
    default_rest_seconds: int | None
    default_duration_seconds: int | None
    media_url: str | None
    is_active: bool
    editable: bool = Field(description="Whether the caller may edit/archive it.")
    created_at: datetime
    updated_at: datetime


class CategoryCount(ResponseSchema):
    category: ExerciseCategory
    count: int


class ExerciseFacets(ResponseSchema):
    categories: list[CategoryCount]
    equipment: list[str]
