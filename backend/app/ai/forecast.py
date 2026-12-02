"""Progress prediction (Milestone 6, Stage 5). Pure, deterministic forecasting on a member's
logged workouts - no database, no network, no LLM.

Approach (deliberately lightweight; scikit-learn/numpy are not installed and not needed at
these data sizes):
* Series: weekly completed workouts (consistency), weekly training volume (kg x reps), and
  per-exercise estimated one-rep max per session (Epley, reps capped at 12).
* Two candidate models: a naive BASELINE (strength: last value; weekly series: mean of the
  last 4 weeks) and a LINEAR TREND (ordinary least squares on time).
* Time-based validation: rolling origin / expanding window - fit on the first k points,
  predict point k, for every k >= MIN_TRAIN. Data is never shuffled; the future is never
  used to predict the past. Each metric reports both MAEs.
* The trend model is used only when it beats the baseline by at least 5% on that validation;
  otherwise the baseline is reported (prefer the simpler model).
* Uncertainty: a HEURISTIC range, not a calibrated prediction interval. Half-width =
  t x RMSE x sqrt(steps ahead), where RMSE comes from the chosen model's one-step-ahead
  validation errors, t is the Student-t 0.90 quantile for that many errors (wider when
  there are few), and steps are weeks (weekly metrics) or sessions at the member's average
  session gap (strength). It would approximate 80% coverage only if errors were roughly
  normal, independent and stable over time; that is not verified and coverage has not
  been measured, so no coverage level is claimed. Each metric states this in `range_method`.
  Confidence (low/medium/high) from validation size and relative error.
* Not enough data -> no prediction, with the reason. Nothing is imputed or invented: weeks
  without a logged workout are real zeros, weeks before the first workout are not used.
* Safety: strength forecasts never project gains above 2.5% per week (the trend is capped and
  the cap is disclosed); forecasts are estimates, never targets or load prescriptions.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

ENGINE = "gymnexus-forecast-v1"
DISCLAIMER = (
    "AI-generated estimates from your logged workouts. They are not guarantees, targets or "
    "medical advice. Never increase weights faster than you can complete every rep with good "
    "form, and stop any exercise that causes pain."
)
MIN_TRAIN = 3
MIN_VALIDATION = 2
MIN_WEEKS = 6
MIN_WORKOUTS = 4
MIN_STRENGTH_SPAN_DAYS = 21
MAX_WEEKLY_GAIN = 0.025  # strength forecasts never exceed +2.5% per week
# Student-t 0.90 quantiles (two-sided 80%) by degrees of freedom; df beyond the table -> normal.
T_90 = {
    1: 3.078,
    2: 1.886,
    3: 1.638,
    4: 1.533,
    5: 1.476,
    6: 1.440,
    7: 1.415,
    8: 1.397,
    9: 1.383,
    10: 1.372,
    12: 1.356,
    15: 1.341,
    20: 1.325,
    30: 1.310,
}
Z_90 = 1.2816
EPLEY_MAX_REPS = 12
MAX_EXERCISES = 5


# --- Inputs ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LoggedSet:
    exercise_id: uuid.UUID
    exercise_name: str
    day: date
    weight_kg: Decimal
    reps: int


@dataclass(frozen=True, slots=True)
class MemberData:
    """The member's real completed workouts (dates) and weighted sets."""

    workout_dates: list[date]
    sets: list[LoggedSet]
    plan_goal: str | None = None
    plan_days_per_week: int | None = None


# --- Outputs --------------------------------------------------------------------------------


@dataclass(slots=True)
class Validation:
    method: str
    points: int
    model_mae: float
    baseline_mae: float
    trend_beats_baseline: bool


@dataclass(slots=True)
class HistoryPoint:
    period: date
    value: float


@dataclass(slots=True)
class ForecastPoint:
    period: date
    value: float
    low: float
    high: float


@dataclass(slots=True)
class Metric:
    key: str
    name: str
    unit: str
    model: str  # linear_trend | baseline
    trend_per_week: float
    confidence: str  # low | medium | high
    history: list[HistoryPoint]
    forecast: list[ForecastPoint]
    validation: Validation
    range_method: str
    supporting_data: str
    explanation: list[str]
    exercise_id: uuid.UUID | None = None


@dataclass(slots=True)
class GoalProgress:
    goal: str
    metric: str
    current: float
    projected: float
    target: float | None
    unit: str
    explanation: str


@dataclass(slots=True)
class Prediction:
    horizon_weeks: int
    data_summary: dict[str, object]
    consistency: Metric | None
    volume: Metric | None
    strength: list[Metric]
    goal_progress: list[GoalProgress]
    insufficient: list[str]
    engine: str = ENGINE
    disclaimer: str = DISCLAIMER
    safety_notes: list[str] = field(default_factory=list)


# --- Models ---------------------------------------------------------------------------------

Model = Callable[[list[float], list[float], float], float]


def fit_line(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Ordinary least squares (slope, intercept); slope 0 when x has no spread."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, my
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    return slope, my - slope * mx


def linear_model(xs: list[float], ys: list[float], x: float) -> float:
    slope, intercept = fit_line(xs, ys)
    return intercept + slope * x


def last_value(xs: list[float], ys: list[float], x: float) -> float:
    return ys[-1]


def recent_mean(xs: list[float], ys: list[float], x: float) -> float:
    tail = ys[-4:]
    return sum(tail) / len(tail)


def rolling_errors(xs: list[float], ys: list[float], model: Model) -> list[float]:
    """One-step-ahead errors with an expanding window (time order preserved)."""
    return [ys[k] - model(xs[:k], ys[:k], xs[k]) for k in range(MIN_TRAIN, len(xs))]


def _mae(errors: list[float]) -> float:
    return sum(abs(e) for e in errors) / len(errors)


def _rmse(errors: list[float]) -> float:
    return math.sqrt(sum(e * e for e in errors) / len(errors))


def _confidence(points: int, rmse: float, level: float) -> str:
    relative = rmse / max(abs(level), 1e-9)
    if points >= 6 and relative <= 0.10:
        return "high"
    if points >= 3 and relative <= 0.25:
        return "medium"
    return "low"


@dataclass(slots=True)
class _Fit:
    model: str
    slope_per_x: float
    predict: Callable[[float], float]
    validation: Validation
    rmse: float


def select_model(xs: list[float], ys: list[float], baseline: Model) -> _Fit:
    trend_errors = rolling_errors(xs, ys, linear_model)
    base_errors = rolling_errors(xs, ys, baseline)
    trend_mae, base_mae = _mae(trend_errors), _mae(base_errors)
    beats = trend_mae < base_mae * 0.95
    validation = Validation(
        method="rolling-origin one-step-ahead (expanding window, time-ordered)",
        points=len(trend_errors),
        model_mae=round(trend_mae if beats else base_mae, 3),
        baseline_mae=round(base_mae, 3),
        trend_beats_baseline=beats,
    )
    if beats:
        slope, intercept = fit_line(xs, ys)
        return _Fit(
            "linear_trend", slope, lambda x: intercept + slope * x, validation, _rmse(trend_errors)
        )
    level = baseline(xs, ys, xs[-1])
    return _Fit("baseline", 0.0, lambda x: level, validation, _rmse(base_errors))


def t_quantile(errors: int) -> float:
    """Student-t 0.90 quantile with df = errors - 1 (conservative table lookup)."""
    df = max(1, errors - 1)
    eligible = [k for k in T_90 if k <= df]
    return T_90[max(eligible)] if df <= 30 else Z_90


def _interval(value: float, rmse: float, steps_ahead: float, errors: int) -> tuple[float, float]:
    half = t_quantile(errors) * rmse * math.sqrt(max(steps_ahead, 1.0))
    return value - half, value + half


def range_method(errors: int, step: str) -> str:
    return (
        f"Heuristic range: forecast +/- {t_quantile(errors):.2f} x RMSE of {errors} held-out "
        f"one-step errors x sqrt({step}s ahead). A rough guide to uncertainty, not a "
        "calibrated interval: its coverage is unverified, and values are clipped to "
        "realistic limits."
    )


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


# --- Weekly metrics -------------------------------------------------------------------------


def weekly_series(
    data: MemberData, today: date
) -> tuple[list[date], list[float], list[float]] | None:
    """Complete weeks from the first workout's week to last week: (weeks, counts, volume)."""
    if not data.workout_dates:
        return None
    first = _monday(min(data.workout_dates))
    this_week = _monday(today)
    weeks = []
    week = first
    while week < this_week:
        weeks.append(week)
        week += timedelta(days=7)
    if not weeks:
        return None
    index = {w: i for i, w in enumerate(weeks)}
    counts = [0.0] * len(weeks)
    volume = [0.0] * len(weeks)
    for day in data.workout_dates:
        if (i := index.get(_monday(day))) is not None:
            counts[i] += 1
    for s in data.sets:
        if (i := index.get(_monday(s.day))) is not None:
            volume[i] += float(s.weight_kg) * s.reps
    return weeks, counts, volume


def _weekly_metric(
    key: str,
    name: str,
    unit: str,
    weeks: list[date],
    values: list[float],
    horizon: int,
    *,
    upper: float | None,
    describe: str,
) -> Metric:
    xs = [float(i) for i in range(len(weeks))]
    fit = select_model(xs, values, recent_mean)
    forecast = []
    for h in range(1, horizon + 1):
        x = xs[-1] + h
        value = max(0.0, fit.predict(x))
        low, high = _interval(value, fit.rmse, h, fit.validation.points)
        if upper is not None:
            value, high = min(value, upper), min(high, upper)
        forecast.append(
            ForecastPoint(
                weeks[-1] + timedelta(days=7 * h),
                round(value, 2),
                round(max(0.0, low), 2),
                round(high, 2),
            )
        )
    level = sum(values[-4:]) / len(values[-4:])
    explanation = [
        f"Based on {len(weeks)} complete weeks ({weeks[0].isoformat()} to "
        f"{weeks[-1].isoformat()}); weeks with no logged workout count as zero.",
        _model_sentence(fit, unit, per="week"),
    ]
    return Metric(
        key=key,
        name=name,
        unit=unit,
        model=fit.model,
        trend_per_week=round(fit.slope_per_x, 3),
        confidence=_confidence(fit.validation.points, fit.rmse, level),
        history=[HistoryPoint(w, round(v, 2)) for w, v in zip(weeks, values, strict=True)],
        forecast=forecast,
        validation=fit.validation,
        range_method=range_method(fit.validation.points, "week"),
        supporting_data=describe,
        explanation=explanation,
    )


def _model_sentence(fit: _Fit, unit: str, *, per: str) -> str:
    v = fit.validation
    if fit.model == "linear_trend":
        return (
            f"A linear trend predicted past {per}s better than the simple baseline "
            f"(average error {v.model_mae} vs {v.baseline_mae} {unit} over {v.points} held-out "
            f"{per}s), so the trend is used."
        )
    return (
        f"A trend did not beat the simple baseline on held-out {per}s (baseline error "
        f"{v.baseline_mae} {unit} over {v.points} checks), so the baseline is used and no "
        "change is projected."
    )


# --- Strength metrics -----------------------------------------------------------------------


def estimated_1rm(weight: Decimal, reps: int) -> float:
    return float(weight) * (1 + min(reps, EPLEY_MAX_REPS) / 30)


def strength_metric(
    exercise_id: uuid.UUID, name: str, sets: list[LoggedSet], horizon: int
) -> Metric | str:
    """A metric, or the reason it can't be predicted."""
    per_day: dict[date, float] = {}
    for s in sets:
        if s.reps <= 0 or s.weight_kg <= 0:
            continue
        per_day[s.day] = max(per_day.get(s.day, 0.0), estimated_1rm(s.weight_kg, s.reps))
    days = sorted(per_day)
    need = MIN_TRAIN + MIN_VALIDATION
    if len(days) < need:
        return f"{name}: {len(days)} weighted session(s) logged; at least {need} are needed."
    span = (days[-1] - days[0]).days
    if span < MIN_STRENGTH_SPAN_DAYS:
        return f"{name}: sessions span only {span} days; at least {MIN_STRENGTH_SPAN_DAYS} needed."
    xs = [float((d - days[0]).days) for d in days]
    ys = [per_day[d] for d in days]
    fit = select_model(xs, ys, last_value)
    last = ys[-1]
    gap_days = (xs[-1] - xs[0]) / (len(xs) - 1)  # average days between logged sessions
    slope_week = fit.slope_per_x * 7
    explanation = [_model_sentence(fit, "kg", per="session")]
    capped = False
    if slope_week > last * MAX_WEEKLY_GAIN:
        slope_week, capped = last * MAX_WEEKLY_GAIN, True
        explanation.append(
            "The raw trend was steeper than a safe rate, so the projection is capped at "
            f"+{MAX_WEEKLY_GAIN:.1%} per week."
        )
    forecast = []
    for h in range(1, horizon + 1):
        if fit.model == "linear_trend":
            value = last + slope_week * h if capped else fit.predict(xs[-1] + 7 * h)
            value = min(value, last * (1 + MAX_WEEKLY_GAIN) ** h)
        else:
            value = last
        sessions_ahead = 7 * h / gap_days
        low, high = _interval(value, fit.rmse, sessions_ahead, fit.validation.points)
        forecast.append(
            ForecastPoint(
                days[-1] + timedelta(days=7 * h),
                round(max(0.0, value), 1),
                round(max(0.0, low), 1),
                round(high, 1),
            )
        )
    explanation.insert(
        0,
        "Estimated one-rep max uses the Epley formula on your heaviest set of each session; "
        "it is an estimate, not a weight to attempt.",
    )
    return Metric(
        key=f"strength:{exercise_id}",
        name=f"{name} - estimated 1RM",
        unit="kg",
        model=fit.model,
        trend_per_week=round(slope_week if fit.model == "linear_trend" else 0.0, 2),
        confidence=_confidence(fit.validation.points, fit.rmse, last),
        history=[HistoryPoint(d, round(per_day[d], 1)) for d in days],
        forecast=forecast,
        validation=fit.validation,
        range_method=range_method(fit.validation.points, "session"),
        supporting_data=(
            f"{len(days)} logged sessions of {name} between {days[0].isoformat()} and "
            f"{days[-1].isoformat()} (heaviest set weight x reps)."
        ),
        explanation=explanation,
        exercise_id=exercise_id,
    )


# --- Prediction -----------------------------------------------------------------------------


def predict(data: MemberData, *, today: date, horizon_weeks: int) -> Prediction:
    insufficient: list[str] = []
    summary: dict[str, object] = {
        "completed_workouts": len(data.workout_dates),
        "first_workout": min(data.workout_dates).isoformat() if data.workout_dates else None,
        "last_workout": max(data.workout_dates).isoformat() if data.workout_dates else None,
        "weighted_sets": len(data.sets),
    }
    consistency = volume = None
    series = weekly_series(data, today)
    if series is None or len(series[0]) < MIN_WEEKS or len(data.workout_dates) < MIN_WORKOUTS:
        observed = len(series[0]) if series else 0
        insufficient.append(
            f"Consistency and volume need at least {MIN_WEEKS} complete weeks and "
            f"{MIN_WORKOUTS} completed workouts; you have {observed} week(s) and "
            f"{len(data.workout_dates)} workout(s)."
        )
    else:
        weeks, counts, vol = series
        summary["weeks_observed"] = len(weeks)
        consistency = _weekly_metric(
            "consistency",
            "Workouts per week",
            "workouts",
            weeks,
            counts,
            horizon_weeks,
            upper=7.0,
            describe=f"{len(data.workout_dates)} completed workouts.",
        )
        if any(vol):
            volume = _weekly_metric(
                "volume",
                "Weekly training volume",
                "kg",
                weeks,
                vol,
                horizon_weeks,
                upper=None,
                describe=f"{len(data.sets)} logged weighted sets (kg x reps).",
            )
        else:
            insufficient.append("Volume needs logged sets with weight and reps.")

    by_exercise: dict[uuid.UUID, list[LoggedSet]] = {}
    for s in data.sets:
        by_exercise.setdefault(s.exercise_id, []).append(s)
    ranked = sorted(
        by_exercise.items(), key=lambda kv: (-len({s.day for s in kv[1]}), kv[1][0].exercise_name)
    )
    strength: list[Metric] = []
    for exercise_id, sets in ranked:
        result = strength_metric(exercise_id, sets[0].exercise_name, sets, horizon_weeks)
        if isinstance(result, str):
            insufficient.append(result)
        elif len(strength) < MAX_EXERCISES:
            strength.append(result)
    if not by_exercise:
        insufficient.append("Strength predictions need logged sets with weight and reps.")

    goals = _goal_progress(data, consistency, strength, horizon_weeks)
    if data.plan_goal and not goals:
        insufficient.append(
            f"Not enough data yet to estimate progress toward your '{data.plan_goal}' goal."
        )
    safety = [
        "Estimates only: real progress depends on sleep, nutrition, stress and recovery.",
        f"Strength projections are capped at +{MAX_WEEKLY_GAIN:.1%} per week; never increase "
        "weights faster than you can complete every rep with good form.",
    ]
    return Prediction(
        horizon_weeks=horizon_weeks,
        data_summary=summary,
        consistency=consistency,
        volume=volume,
        strength=strength,
        goal_progress=goals,
        insufficient=insufficient,
        safety_notes=safety,
    )


def _goal_progress(
    data: MemberData, consistency: Metric | None, strength: list[Metric], horizon: int
) -> list[GoalProgress]:
    goals: list[GoalProgress] = []
    if consistency is not None and data.plan_days_per_week:
        target = float(data.plan_days_per_week)
        recent = [p.value for p in consistency.history[-4:]]
        current = sum(recent) / len(recent)
        projected = sum(p.value for p in consistency.forecast) / len(consistency.forecast)
        goals.append(
            GoalProgress(
                goal=data.plan_goal or "plan",
                metric="plan adherence",
                current=round(current / target * 100, 1),
                projected=round(projected / target * 100, 1),
                target=100.0,
                unit="% of planned days",
                explanation=(
                    f"Your plan has {data.plan_days_per_week} training days per week; you "
                    f"averaged {current:.1f} over the last {len(recent)} weeks."
                ),
            )
        )
    if strength and data.plan_goal in ("strength", "muscle_building"):
        top = strength[0]
        start, now = top.history[0].value, top.history[-1].value
        end = top.forecast[-1].value
        goals.append(
            GoalProgress(
                goal=data.plan_goal,
                metric=top.name,
                current=round((now - start) / start * 100, 1),
                projected=round((end - start) / start * 100, 1),
                target=None,
                unit="% change since first logged session",
                explanation=(
                    f"Change in estimated 1RM since {top.history[0].period.isoformat()}, and "
                    f"the {horizon}-week estimate ({top.confidence} confidence)."
                ),
            )
        )
    return goals
