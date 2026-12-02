"""Workout Recommendation Engine (Milestone 6, Stage 4). Pure, deterministic, rule-based.

No LLM calls and no randomness: the same inputs always give the same output, and every
recommendation carries plain-language reasons. Inputs are the request (goal, level,
equipment, time, focus), the exercise library, recorded training restrictions and - only
when the member consented - their real workout history. Nothing is inferred beyond that
data: without history the engine says so and uses conservative defaults.

Statistics are tiny (a least-squares trend over a few sessions, overlap-based exercise
similarity), so they are implemented directly instead of adding scikit-learn/numpy.

Safety rules
* "current pain" -> no workout, stop-and-see-a-professional advice instead.
* Restricted categories, exercise types and exercises, and a max difficulty, are never
  recommended. Beginners never get plyometric or advanced exercises.
* Volume caps per level; load increases are at most 5% (or one small plate) per step and
  only after the target reps were actually completed; long breaks reduce the load.
* "rehabilitation_support" only yields gentle mobility/stretching/balance work and defers
  to the member's physiotherapist.
* Six or more completed workouts in the last 7 days -> an active-recovery session.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

ENGINE = "gymnexus-rules-v1"
DISCLAIMER = (
    "AI-generated recommendation (rule-based, created automatically by GymNexus). It is "
    "general fitness guidance, not medical advice. Stop any exercise that causes pain and "
    "ask a trainer or a health professional if you are unsure."
)
PAIN_MESSAGE = (
    "You told us you currently have pain or an injury, so no workout is recommended. Please "
    "don't train through pain - rest, and see a doctor or physiotherapist before training "
    "again. A trainer can then adapt your programme to their advice."
)

LEVELS = ("beginner", "intermediate", "advanced")
FREE_EQUIPMENT = {"bodyweight", "mat", "none", "floor"}
RECOVERY_HOURS = 48
MAX_SETS = {"beginner": 14, "intermediate": 20, "advanced": 24}
MAX_SET_PER_EXERCISE = {"beginner": 3, "intermediate": 4, "advanced": 5}
LOAD_STEP_KG = {"legs": Decimal("5"), "full_body": Decimal("5")}
DEFAULT_LOAD_STEP = Decimal("2.5")
MAX_INCREASE = Decimal("0.05")
BREAK_DAYS = 14


@dataclass(frozen=True, slots=True)
class Template:
    sets: int
    reps_min: int
    reps_max: int
    rest: int
    types: tuple[str, ...]
    order: tuple[str, ...]
    cardio_blocks: int  # cardio exercises (10 min each) added to the session
    why: str


TEMPLATES: dict[str, Template] = {
    "strength": Template(
        4,
        4,
        6,
        150,
        ("strength",),
        ("legs", "back", "chest", "shoulders", "core", "arms"),
        0,
        "Strength: fewer reps with longer rest, built around compound lifts.",
    ),
    "muscle_building": Template(
        3,
        8,
        12,
        90,
        ("strength",),
        ("legs", "chest", "back", "shoulders", "arms", "core"),
        0,
        "Muscle building: moderate reps (8-12) and enough sets per muscle group.",
    ),
    "endurance": Template(
        2,
        15,
        20,
        45,
        ("strength", "cardio"),
        ("full_body", "legs", "back", "core", "chest"),
        2,
        "Endurance: higher reps, short rest and steady cardio.",
    ),
    "weight_management": Template(
        3,
        12,
        15,
        45,
        ("strength", "cardio"),
        ("full_body", "legs", "back", "chest", "core", "shoulders"),
        1,
        "Weight management: circuit-style resistance work plus cardio to raise energy use.",
    ),
    "general_fitness": Template(
        3,
        10,
        12,
        60,
        ("strength", "cardio"),
        ("legs", "chest", "back", "core", "shoulders", "arms"),
        1,
        "General fitness: a balanced full-body session with some cardio.",
    ),
    "rehabilitation_support": Template(
        2,
        8,
        10,
        30,
        ("mobility", "stretching", "balance"),
        ("full_body", "core", "legs"),
        0,
        "Rehabilitation support: gentle mobility and balance only. Follow your "
        "physiotherapist's plan; they decide what is appropriate for your condition.",
    ),
}
RECOVERY_TEMPLATE = Template(
    1,
    8,
    10,
    30,
    ("mobility", "stretching", "balance", "cardio"),
    ("full_body", "core", "cardio", "legs"),
    1,
    "Active recovery: light movement to recover from a high training load.",
)


# --- Inputs ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExerciseInfo:
    id: uuid.UUID
    name: str
    category: str
    exercise_type: str
    difficulty: str
    equipment: tuple[str, ...]
    muscles: tuple[str, ...]
    default_sets: int | None = None
    default_rest: int | None = None


@dataclass(frozen=True, slots=True)
class Restrictions:
    avoid_categories: frozenset[str] = frozenset()
    avoid_types: frozenset[str] = frozenset()
    avoid_exercise_ids: frozenset[uuid.UUID] = frozenset()
    max_difficulty: str | None = None

    @property
    def any(self) -> bool:
        return bool(
            self.avoid_categories
            or self.avoid_types
            or self.avoid_exercise_ids
            or self.max_difficulty
        )


@dataclass(frozen=True, slots=True)
class SessionPerformance:
    day: date
    top_weight_kg: Decimal | None  # None = bodyweight/duration only
    reps_at_top: int | None


@dataclass(frozen=True, slots=True)
class History:
    """The member's real records (only loaded with personal-data consent)."""

    completed_last_7: int = 0
    completed_last_28: int = 0
    last_completed: date | None = None
    last_trained: dict[str, datetime] = field(default_factory=dict)  # category -> time
    performance: dict[uuid.UUID, list[SessionPerformance]] = field(default_factory=dict)
    plan_goal: str | None = None
    plan_difficulty: str | None = None


@dataclass(frozen=True, slots=True)
class Request:
    goal: str | None = None
    level: str | None = None
    equipment: frozenset[str] | None = None  # None = full gym available
    minutes: int = 45
    focus: str | None = None
    current_pain: bool = False


@dataclass(frozen=True, slots=True)
class PlanInfo:
    id: uuid.UUID
    name: str
    goal: str
    difficulty: str
    days_per_week: int
    duration_weeks: int
    exercises: tuple[ExerciseInfo, ...]


# --- Outputs --------------------------------------------------------------------------------


@dataclass(slots=True)
class Prescription:
    exercise_id: uuid.UUID
    name: str
    category: str
    exercise_type: str
    sets: int
    reps: str | None
    duration_minutes: int | None
    rest_seconds: int
    suggested_load_kg: Decimal | None = None
    progression: str | None = None
    substituted_for: str | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Recommendation:
    goal: str
    level: str
    personalized: bool
    estimated_minutes: int
    warm_up: str | None
    cool_down: str | None
    exercises: list[Prescription]
    reasons: list[str]
    data_used: list[str]
    safety_notes: list[str]
    engine: str = ENGINE
    disclaimer: str = DISCLAIMER


@dataclass(slots=True)
class Alternative:
    exercise_id: uuid.UUID
    name: str
    category: str
    equipment: list[str]
    similarity: float
    reasons: list[str]


@dataclass(slots=True)
class PlanSuggestion:
    plan_id: uuid.UUID
    name: str
    goal: str
    difficulty: str
    days_per_week: int
    duration_weeks: int
    score: int
    reasons: list[str]


# --- Helpers --------------------------------------------------------------------------------


def _word(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def normalize_equipment(name: str) -> str:
    return " ".join(_word(w) for w in name.lower().replace("-", " ").split())


def equipment_ok(exercise: ExerciseInfo, available: frozenset[str] | None) -> bool:
    return not missing_equipment(exercise, available)


def missing_equipment(exercise: ExerciseInfo, available: frozenset[str] | None) -> list[str]:
    if available is None:
        return []
    have = {normalize_equipment(a) for a in available}
    missing = []
    for requirement in exercise.equipment:
        if "(optional)" in requirement.lower():
            continue
        options = [normalize_equipment(o) for o in requirement.lower().split(" or ")]
        if not any(o in FREE_EQUIPMENT or o in have for o in options):
            missing.append(requirement)
    return missing


def _level_rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def restriction_reason(exercise: ExerciseInfo, r: Restrictions) -> str | None:
    if exercise.id in r.avoid_exercise_ids:
        return "this exercise is on your restricted list"
    if exercise.category in r.avoid_categories:
        return f"{exercise.category.replace('_', ' ')} exercises are restricted for you"
    if exercise.exercise_type in r.avoid_types:
        return f"{exercise.exercise_type} exercises are restricted for you"
    if r.max_difficulty and _level_rank(exercise.difficulty) > _level_rank(r.max_difficulty):
        return f"exercises above {r.max_difficulty} level are restricted for you"
    return None


def allowed_for_level(exercise: ExerciseInfo, level: str) -> bool:
    if _level_rank(exercise.difficulty) > _level_rank(level):
        return False
    return not (level == "beginner" and exercise.exercise_type == "plyometric")


def _trend(values: list[float]) -> float:
    """Least-squares slope per session (0 for fewer than 3 points)."""
    n = len(values)
    if n < 3:
        return 0.0
    mean_x, mean_y = (n - 1) / 2, sum(values) / n
    num = sum((i - mean_x) * (v - mean_y) for i, v in enumerate(values))
    den = sum((i - mean_x) ** 2 for i in range(n))
    return num / den if den else 0.0


def _round_down(value: Decimal, step: Decimal = Decimal("0.5")) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


# --- Progression ----------------------------------------------------------------------------


def progression(
    exercise: ExerciseInfo,
    sessions: list[SessionPerformance],
    template: Template,
    today: date,
) -> tuple[Decimal | None, str]:
    """(suggested load, explanation) from the member's logged sets for this exercise."""
    if not sessions:
        return None, (
            "No logged sets for this exercise yet: choose a weight you can lift for every rep "
            "with good form."
        )
    last = sessions[-1]
    when = last.day.isoformat()
    if last.top_weight_kg is None or last.reps_at_top is None:
        if last.reps_at_top is not None and last.reps_at_top >= template.reps_max:
            return None, (
                f"Last time ({when}) you reached {last.reps_at_top} reps: add 1-2 reps or one "
                "set next time."
            )
        return None, f"Repeat what you logged on {when} until all reps feel controlled."
    weight, reps = last.top_weight_kg, last.reps_at_top
    if (today - last.day).days >= BREAK_DAYS:
        lighter = _round_down(weight * Decimal("0.9"))
        return lighter, (
            f"Your last logged session was {when}, over {BREAK_DAYS} days ago: restart at about "
            f"90% ({lighter} kg) of the {weight} kg you used and build back up."
        )
    estimates = [
        float(s.top_weight_kg) * (1 + (s.reps_at_top or 0) / 30)
        for s in sessions[-6:]
        if s.top_weight_kg is not None
    ]
    slope = _trend(estimates)
    trend = (
        " Your estimated strength has been rising."
        if slope > 0.25
        else " Your estimated strength has dipped recently, so hold the load."
        if slope < -0.25
        else ""
    )
    if reps >= template.reps_max and slope >= -0.25:
        step = LOAD_STEP_KG.get(exercise.category, DEFAULT_LOAD_STEP)
        increase = max(Decimal("0.5"), _round_down(min(step, weight * MAX_INCREASE)))
        suggested = weight + increase
        return suggested, (
            f"On {when} you did {reps} reps at {weight} kg (target {template.reps_min}-"
            f"{template.reps_max}): a small increase to {suggested} kg (+{increase} kg, at "
            f"most 5%) keeps progress safe.{trend}"
        )
    return weight, (
        f"On {when} you did {reps} reps at {weight} kg: stay at {weight} kg until you reach "
        f"{template.reps_max} reps on every set.{trend}"
    )


# --- Session recommendation -----------------------------------------------------------------


def _resolve(request: Request, history: History | None) -> tuple[str, str, list[str]]:
    reasons: list[str] = []
    goal = request.goal or (history.plan_goal if history else None)
    if request.goal:
        reasons.append(f"Goal '{goal}' as requested.")
    elif goal:
        reasons.append(f"Goal '{goal}' taken from your current workout plan.")
    else:
        goal = "general_fitness"
        reasons.append("No goal given or on record: using a balanced general-fitness session.")
    if goal not in TEMPLATES:
        goal = "general_fitness"
    level = request.level or (history.plan_difficulty if history else None)
    if request.level:
        reasons.append(f"Experience level '{level}' as requested.")
    elif level:
        reasons.append(f"Experience level '{level}' taken from your current workout plan.")
    else:
        level = "beginner"
        reasons.append("No experience level given or on record: defaulting to beginner.")
    return goal, level if level in LEVELS else "beginner", reasons


def recommend_session(
    request: Request,
    exercises: list[ExerciseInfo],
    restrictions: Restrictions,
    history: History | None,
    *,
    now: datetime,
) -> Recommendation:
    goal, level, reasons = _resolve(request, history)
    data_used = ["your request"]
    safety: list[str] = []
    if restrictions.any:
        data_used.append("recorded training restrictions")
        safety.append("Your recorded training restrictions were applied.")
    if history is not None:
        data_used.append("your workout history (with your consent)")
    else:
        reasons.append(
            "Workout history was not used (no personal-data consent or no linked member "
            "record), so this is general, not personalised."
        )
    if request.current_pain:
        return Recommendation(
            goal=goal,
            level=level,
            personalized=False,
            estimated_minutes=0,
            warm_up=None,
            cool_down=None,
            exercises=[],
            reasons=reasons,
            data_used=data_used,
            safety_notes=[PAIN_MESSAGE],
        )

    template = TEMPLATES[goal]
    if history is not None and history.completed_last_7 >= 6:
        template = RECOVERY_TEMPLATE
        reasons.append(
            f"You completed {history.completed_last_7} workouts in the last 7 days, so an "
            "active-recovery session is recommended to avoid overtraining."
        )
    elif history is not None and history.completed_last_28 == 0 and history.last_completed:
        reasons.append(
            "No completed workouts in the last 28 days: volume is reduced by one set to ease "
            "you back in."
        )
    reasons.append(template.why)
    if goal == "rehabilitation_support":
        safety.append("Rehabilitation is led by a physiotherapist; this is gentle support only.")

    sets = min(template.sets, MAX_SET_PER_EXERCISE[level])
    if history is not None and history.completed_last_28 == 0 and history.last_completed:
        sets = max(1, sets - 1)

    # Recovery: muscle groups trained in the last 48 hours are skipped (strength work).
    recent: dict[str, datetime] = {}
    if history is not None:
        recent = {
            cat: at
            for cat, at in history.last_trained.items()
            if now - at < timedelta(hours=RECOVERY_HOURS) and cat != "cardio"
        }
        for cat, at in sorted(recent.items()):
            reasons.append(
                f"You trained {cat.replace('_', ' ')} on {at.date().isoformat()}; it gets "
                f"{RECOVERY_HOURS} hours to recover, so it is skipped today."
            )

    restricted_names: list[str] = []
    eligible: list[ExerciseInfo] = []
    for ex in exercises:
        if ex.exercise_type not in template.types or not allowed_for_level(ex, level):
            continue
        if restriction_reason(ex, restrictions):
            restricted_names.append(ex.name)
            continue
        eligible.append(ex)
    if restricted_names:
        safety.append(f"{len(restricted_names)} exercise(s) were excluded by your restrictions.")

    def score(ex: ExerciseInfo) -> tuple[int, int, str]:
        points = 0
        if request.focus and ex.category == request.focus:
            points += 3
        if len(ex.muscles) >= 3:
            points += 1  # compound movements first
        if ex.difficulty == level:
            points += 1
        return (-points, 0, ex.name)

    order = list(template.order)
    if request.focus and request.focus in order:
        order.remove(request.focus)
        order.insert(0, request.focus)
        reasons.append(f"Focus on {request.focus.replace('_', ' ')} as requested.")
    if history is not None and history.last_trained:
        # least recently trained muscle groups first
        oldest = datetime.min.replace(tzinfo=now.tzinfo)
        order.sort(key=lambda c: (c != request.focus, history.last_trained.get(c, oldest)))

    warm = 8 if request.minutes >= 45 else 5
    cool = 5
    budget = max(5, request.minutes - warm - cool)
    used_minutes = 0.0
    total_sets = 0
    chosen: list[Prescription] = []
    chosen_ids: set[uuid.UUID] = set()
    today = now.date()

    def add(ex: ExerciseInfo, substituted: ExerciseInfo | None) -> bool:
        nonlocal used_minutes, total_sets
        if ex.exercise_type == "cardio":
            minutes = 10
            item = Prescription(
                ex.id,
                ex.name,
                ex.category,
                ex.exercise_type,
                1,
                None,
                minutes,
                0,
                reasons=["Steady, moderate-intensity cardio (you can still talk)."],
            )
            cost, set_cost = float(minutes), 0
        else:
            n = sets
            cost = n * (40 + template.rest) / 60 + 1
            set_cost = n
            item = Prescription(
                ex.id,
                ex.name,
                ex.category,
                ex.exercise_type,
                n,
                f"{template.reps_min}-{template.reps_max}",
                None,
                template.rest,
                reasons=[f"Covers {ex.category.replace('_', ' ')} ({', '.join(ex.muscles[:3])})."]
                if ex.muscles
                else [f"Covers {ex.category.replace('_', ' ')}."],
            )
            if history is not None and ex.exercise_type == "strength":
                load, why = progression(ex, history.performance.get(ex.id, []), template, today)
                item.suggested_load_kg, item.progression = load, why
        if used_minutes + cost > budget or total_sets + set_cost > MAX_SETS[level]:
            return False
        if substituted is not None:
            missing = ", ".join(missing_equipment(substituted, request.equipment))
            item.substituted_for = substituted.name
            item.reasons.append(
                f"Replaces {substituted.name}, which needs equipment you don't have ({missing})."
            )
        used_minutes += cost
        total_sets += set_cost
        chosen.append(item)
        chosen_ids.add(ex.id)
        return True

    # Cardio blocks are reserved first (so they always fit), then listed last.
    cardio = sorted(
        (e for e in eligible if e.exercise_type == "cardio" and equipment_ok(e, request.equipment)),
        key=score,
    )
    for ex in cardio[: template.cardio_blocks]:
        if budget - used_minutes - 10 >= 10:  # keep at least 10 minutes for other work
            add(ex, None)
    strength_types = tuple(t for t in template.types if t != "cardio")
    for _round in range(2):
        for category in order:
            if category in recent and template is not RECOVERY_TEMPLATE:
                continue
            pool = [
                e
                for e in eligible
                if e.category == category
                and e.id not in chosen_ids
                and e.exercise_type in strength_types
            ]
            if not pool:
                continue
            ideal = min(pool, key=score)
            usable = [e for e in pool if equipment_ok(e, request.equipment)]
            if not usable:
                continue
            pick = min(usable, key=score)
            add(pick, ideal if pick.id != ideal.id else None)
        if used_minutes >= budget * 0.8:
            break
    chosen.sort(key=lambda p: p.exercise_type == "cardio")  # stable: cardio at the end

    if not chosen:
        reasons.append(
            "No suitable exercises matched your equipment, time and restrictions; ask a "
            "trainer to build a session with you."
        )
    if history is not None and any(p.suggested_load_kg is not None for p in chosen):
        safety.append("Load increases are capped at 5% per step and only after hitting all reps.")
    return Recommendation(
        goal=goal,
        level=level,
        personalized=history is not None,
        estimated_minutes=round(used_minutes) + warm + cool if chosen else 0,
        warm_up=f"{warm} minutes of easy cardio and dynamic mobility." if chosen else None,
        cool_down=f"{cool} minutes of easy walking and gentle stretching." if chosen else None,
        exercises=chosen,
        reasons=reasons,
        data_used=data_used,
        safety_notes=safety,
    )


# --- Alternatives ---------------------------------------------------------------------------


def alternatives(
    target: ExerciseInfo,
    exercises: list[ExerciseInfo],
    *,
    equipment: frozenset[str] | None,
    restrictions: Restrictions,
    level: str = "advanced",
    limit: int = 3,
) -> list[Alternative]:
    """Similar exercises (same muscle group / muscles / type) that the member can do with the
    available equipment and their restrictions."""
    target_muscles = set(target.muscles)
    found: list[Alternative] = []
    for ex in exercises:
        if ex.id == target.id or not equipment_ok(ex, equipment):
            continue
        if restriction_reason(ex, restrictions) or not allowed_for_level(ex, level):
            continue
        muscles = set(ex.muscles)
        overlap = (
            len(muscles & target_muscles) / len(muscles | target_muscles)
            if muscles | target_muscles
            else 0.0
        )
        similarity = (
            (0.5 if ex.category == target.category else 0.0)
            + 0.35 * overlap
            + (0.15 if ex.exercise_type == target.exercise_type else 0.0)
        )
        if similarity < 0.5:
            continue
        reasons = []
        if ex.category == target.category:
            reasons.append(f"Same muscle group ({ex.category.replace('_', ' ')}).")
        shared = sorted(muscles & target_muscles)
        if shared:
            reasons.append(f"Works the same muscles: {', '.join(shared[:3])}.")
        needs = [e for e in ex.equipment if "(optional)" not in e.lower()]
        reasons.append(f"Needs only: {', '.join(needs)}." if needs else "Needs no equipment.")
        found.append(
            Alternative(
                ex.id, ex.name, ex.category, list(ex.equipment), round(similarity, 2), reasons
            )
        )
    found.sort(key=lambda a: (-a.similarity, a.name))
    return found[:limit]


# --- Plan suggestions (trainers) ------------------------------------------------------------


def suggest_plans(
    plans: list[PlanInfo],
    *,
    goal: str,
    level: str,
    restrictions: Restrictions,
    equipment: frozenset[str] | None,
    days_per_week: int | None,
    limit: int = 3,
) -> list[PlanSuggestion]:
    suggestions: list[PlanSuggestion] = []
    for plan in plans:
        if _level_rank(plan.difficulty) > _level_rank(level):
            continue
        if any(restriction_reason(ex, restrictions) for ex in plan.exercises):
            continue  # conflicts with recorded restrictions
        if any(not equipment_ok(ex, equipment) for ex in plan.exercises):
            continue
        points, reasons = 0, []
        if plan.goal == goal:
            points += 3
            reasons.append(f"Matches the goal '{goal}'.")
        if plan.difficulty == level:
            points += 2
            reasons.append(f"Designed for {level} level.")
        else:
            reasons.append(f"Easier ({plan.difficulty}) than the member's {level} level.")
        if days_per_week is not None and plan.days_per_week <= days_per_week:
            points += 1
            reasons.append(f"Fits {days_per_week} training days per week.")
        if restrictions.any:
            reasons.append("Contains no exercises that conflict with recorded restrictions.")
        if equipment is not None:
            reasons.append("Uses only the available equipment.")
        if points == 0:
            continue
        suggestions.append(
            PlanSuggestion(
                plan.id,
                plan.name,
                plan.goal,
                plan.difficulty,
                plan.days_per_week,
                plan.duration_weeks,
                points,
                reasons,
            )
        )
    suggestions.sort(key=lambda s: (-s.score, s.name))
    return suggestions[:limit]
