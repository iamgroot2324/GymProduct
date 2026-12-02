"""Workout recommendation engine (Milestone 6, Stage 4): quality, safety, missing data,
alternatives, progression and plan suggestions - pure and offline, on the real seeded
exercise library."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.ai import recommender as rec
from app.core.config import BACKEND_DIR

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
TODAY = NOW.date()


def _library() -> list[rec.ExerciseInfo]:
    path = next((BACKEND_DIR / "alembic" / "versions").glob("*_0005_training_*.py"))
    spec = importlib.util.spec_from_file_location("_m0005", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [
        rec.ExerciseInfo(
            id=e["id"],
            name=e["name"],
            category=e["category"],
            exercise_type=e["exercise_type"],
            difficulty=e["difficulty"],
            equipment=tuple(e["equipment"]),
            muscles=tuple(e["target_muscles"]),
        )
        for e in module.SYSTEM_EXERCISES
    ]


LIB = _library()
BY_NAME = {e.name: e for e in LIB}
BY_ID = {e.id: e for e in LIB}


def session(
    request: rec.Request, history: rec.History | None = None, **r: Any
) -> rec.Recommendation:
    return rec.recommend_session(request, LIB, rec.Restrictions(**r), history, now=NOW)


def test_equipment_matching_normalizes_free_text() -> None:
    goblet = rec.ExerciseInfo(
        uuid.uuid4(), "x", "legs", "strength", "beginner", ("dumbbell or kettlebell",), ()
    )
    assert rec.equipment_ok(goblet, frozenset({"Kettlebells"}))
    assert not rec.equipment_ok(goblet, frozenset({"barbell"}))
    optional = rec.ExerciseInfo(
        uuid.uuid4(),
        "y",
        "core",
        "strength",
        "beginner",
        ("weight plate (optional)", "bodyweight"),
        (),
    )
    assert rec.equipment_ok(optional, frozenset())
    assert rec.equipment_ok(goblet, None)  # None = fully equipped gym


def test_missing_data_gives_safe_explained_defaults() -> None:
    result = session(rec.Request(minutes=45))
    assert (result.goal, result.level, result.personalized) == (
        "general_fitness",
        "beginner",
        False,
    )
    assert any("defaulting to beginner" in r for r in result.reasons)
    assert any("not personalised" in r for r in result.reasons)
    assert result.exercises and result.estimated_minutes <= 45
    for item in result.exercises:
        ex = BY_ID[item.exercise_id]
        assert ex.difficulty == "beginner" and ex.exercise_type != "plyometric"
        assert item.reasons and item.suggested_load_kg is None and item.progression is None
    assert sum(i.sets for i in result.exercises if i.exercise_type != "cardio") <= 14
    assert any(i.exercise_type == "cardio" for i in result.exercises)  # general fitness
    # deterministic
    assert session(rec.Request(minutes=45)) == result


def test_goal_level_and_focus_shape_the_session() -> None:
    strength = session(rec.Request(goal="strength", level="advanced", minutes=75, focus="back"))
    assert strength.exercises[0].category == "back"
    assert all(i.reps == "4-6" and i.rest_seconds == 150 for i in strength.exercises)
    assert all(i.sets <= 5 for i in strength.exercises)
    assert sum(i.sets for i in strength.exercises) <= 24
    endurance = session(rec.Request(goal="endurance", minutes=60))
    assert sum(1 for i in endurance.exercises if i.exercise_type == "cardio") == 2


def test_restrictions_are_never_violated() -> None:
    result = session(
        rec.Request(goal="muscle_building", level="advanced", minutes=90),
        avoid_categories=frozenset({"legs", "shoulders"}),
        avoid_types=frozenset({"plyometric"}),
        avoid_exercise_ids=frozenset({BY_NAME["Barbell Bench Press"].id}),
        max_difficulty="intermediate",
    )
    assert result.exercises
    for item in result.exercises:
        ex = BY_ID[item.exercise_id]
        assert ex.category not in {"legs", "shoulders"} and ex.exercise_type != "plyometric"
        assert ex.name != "Barbell Bench Press" and ex.difficulty != "advanced"
    assert any("restrictions" in n for n in result.safety_notes)


def test_equipment_substitution_is_explained() -> None:
    result = session(
        rec.Request(
            goal="strength",
            level="intermediate",
            minutes=60,
            equipment=frozenset({"dumbbells", "flat bench"}),
        )
    )
    assert result.exercises
    for item in result.exercises:
        assert rec.equipment_ok(BY_ID[item.exercise_id], frozenset({"dumbbells", "flat bench"}))
    substituted = [i for i in result.exercises if i.substituted_for]
    assert substituted and all("equipment you don't have" in i.reasons[-1] for i in substituted)


def test_pain_means_no_workout() -> None:
    result = session(rec.Request(current_pain=True))
    assert result.exercises == [] and result.estimated_minutes == 0
    assert "don't train through pain" in result.safety_notes[0]


def test_recovery_and_overtraining_from_real_history() -> None:
    history = rec.History(
        completed_last_7=2,
        completed_last_28=6,
        last_completed=TODAY,
        last_trained={"legs": NOW - timedelta(hours=20), "chest": NOW - timedelta(days=4)},
        plan_goal="strength",
        plan_difficulty="intermediate",
    )
    result = session(rec.Request(minutes=60), history)
    assert result.personalized and (result.goal, result.level) == ("strength", "intermediate")
    assert all(i.category != "legs" for i in result.exercises)
    assert any("You trained legs on" in r for r in result.reasons)
    assert "your workout history (with your consent)" in result.data_used

    busy = rec.History(completed_last_7=6, completed_last_28=12, last_completed=TODAY)
    recovery = session(rec.Request(goal="strength", level="advanced"), busy)
    assert any("active-recovery" in r for r in recovery.reasons)
    assert all(
        i.exercise_type in {"mobility", "stretching", "balance", "cardio"}
        for i in recovery.exercises
    )


def test_rehabilitation_support_is_gentle_only() -> None:
    result = session(rec.Request(goal="rehabilitation_support", level="advanced"))
    assert all(i.exercise_type in {"mobility", "stretching", "balance"} for i in result.exercises)
    assert any("physiotherapist" in n for n in result.safety_notes)


BENCH = BY_NAME["Barbell Bench Press"]
STRENGTH = rec.TEMPLATES["strength"]


def perf(days_ago: int, kg: str | None, reps: int | None) -> rec.SessionPerformance:
    return rec.SessionPerformance(
        TODAY - timedelta(days=days_ago), Decimal(kg) if kg else None, reps
    )


@pytest.mark.parametrize(
    ("sessions", "load", "phrase"),
    [
        ([], None, "No logged sets"),
        ([perf(3, "100", 6)], Decimal("102.5"), "at most 5%"),
        ([perf(3, "20", 6)], Decimal("21.0"), "+1.0 kg"),
        ([perf(3, "100", 4)], Decimal("100"), "stay at 100 kg"),
        ([perf(20, "100", 6)], Decimal("90.0"), "over 14 days ago"),
        ([perf(9, "100", 6), perf(6, "95", 6), perf(3, "90", 6)], Decimal("90"), "dipped"),
        ([perf(3, None, 6)], None, "add 1-2 reps"),
    ],
)
def test_progression_is_conservative_and_grounded(
    sessions: list[rec.SessionPerformance], load: Decimal | None, phrase: str
) -> None:
    suggested, why = rec.progression(BENCH, sessions, STRENGTH, TODAY)
    assert suggested == load and phrase in why
    if sessions and sessions[-1].top_weight_kg and suggested:
        assert suggested <= sessions[-1].top_weight_kg * Decimal("1.05")


def test_alternatives_respect_equipment_and_restrictions() -> None:
    alts = rec.alternatives(
        BENCH,
        LIB,
        equipment=frozenset({"dumbbells", "flat bench"}),
        restrictions=rec.Restrictions(),
    )
    assert alts and all(a.category == "chest" for a in alts)
    assert all("barbell" not in " ".join(a.equipment).lower() for a in alts)
    assert all(a.reasons for a in alts)
    blocked = rec.alternatives(
        BENCH,
        LIB,
        equipment=None,
        restrictions=rec.Restrictions(avoid_categories=frozenset({"chest"})),
    )
    assert all(a.category != "chest" for a in blocked)


def test_plan_suggestions_rank_and_filter() -> None:
    squat = (
        BY_NAME["Barbell Back Squat"]
        if "Barbell Back Squat" in BY_NAME
        else next(e for e in LIB if e.category == "legs")
    )

    def plan(name: str, goal: str, difficulty: str, *exercises: rec.ExerciseInfo) -> rec.PlanInfo:
        return rec.PlanInfo(uuid.uuid4(), name, goal, difficulty, 3, 8, exercises)

    plans = [
        plan("Match", "strength", "beginner", BY_NAME["Plank"]),
        plan("Too hard", "strength", "advanced", BY_NAME["Plank"]),
        plan("Has legs", "strength", "beginner", squat),
        plan("Other goal", "endurance", "beginner", BY_NAME["Plank"]),
    ]
    found = rec.suggest_plans(
        plans,
        goal="strength",
        level="beginner",
        restrictions=rec.Restrictions(avoid_categories=frozenset({"legs"})),
        equipment=None,
        days_per_week=3,
    )
    assert [p.name for p in found] == ["Match", "Other goal"]
    assert "Matches the goal 'strength'." in found[0].reasons
