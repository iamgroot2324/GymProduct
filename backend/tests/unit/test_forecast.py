"""Progress prediction engine (Milestone 6, Stage 5) on SYNTHETIC test series only:
accuracy vs baseline on held-out future points, model selection, insufficient/irregular
data, uncertainty and the strength safety cap."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.ai import forecast as fc

BENCH = uuid.UUID(int=1)
START = date(2026, 6, 1)  # a Monday
TODAY = date(2026, 12, 2)
NOISE = [0.0, 0.6, -0.4, 0.3, -0.6, 0.5, -0.2, 0.4, -0.5, 0.2, -0.3, 0.6, -0.1, 0.3]


def sessions(weights: list[float], every_days: int = 7, reps: int = 5) -> list[fc.LoggedSet]:
    return [
        fc.LoggedSet(
            BENCH,
            "Bench Press",
            START + timedelta(days=every_days * i),
            Decimal(str(round(w, 1))),
            reps,
        )
        for i, w in enumerate(weights)
    ]


def growing(n: int, start: float = 60.0, per_session: float = 1.0) -> list[float]:
    return [start + per_session * i + NOISE[i % len(NOISE)] for i in range(n)]


def test_trend_beats_baseline_on_held_out_future() -> None:
    """Fit on the first 9 synthetic sessions, score on the 3 that follow (never seen)."""
    full = growing(12)
    train, future = full[:9], full[9:]
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(train), horizon=3)
    assert isinstance(metric, fc.Metric)
    assert metric.model == "linear_trend" and metric.validation.trend_beats_baseline
    assert metric.validation.model_mae < metric.validation.baseline_mae
    truth = [fc.estimated_1rm(Decimal(str(round(w, 1))), 5) for w in future]
    model_err = sum(abs(p.value - t) for p, t in zip(metric.forecast, truth, strict=True)) / 3
    baseline = metric.history[-1].value  # naive persistence
    baseline_err = sum(abs(baseline - t) for t in truth) / 3
    assert model_err < baseline_err / 2
    assert all(p.low <= t <= p.high for p, t in zip(metric.forecast, truth, strict=True))
    assert metric.confidence in ("medium", "high")
    assert "9 logged sessions of Bench Press" in metric.supporting_data


def test_flat_noisy_history_projects_no_real_trend() -> None:
    flat = [70 + NOISE[i] * 2 for i in range(10)]
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(flat), horizon=4)
    assert isinstance(metric, fc.Metric)
    # Whichever model wins validation, no meaningful progress is invented from noise.
    assert abs(metric.trend_per_week) < 0.5
    assert all(abs(p.value - metric.history[-1].value) < 5 for p in metric.forecast)


def test_step_like_history_keeps_the_baseline() -> None:
    steps = [
        70.0,
        70.0,
        72.0,
        72.0,
        72.0,
        69.0,
        69.0,
        69.0,
        71.0,
        71.0,
    ]  # persistence is the best predictor
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(steps), horizon=4)
    assert isinstance(metric, fc.Metric)
    assert metric.model == "baseline" and metric.trend_per_week == 0
    assert not metric.validation.trend_beats_baseline
    assert len({p.value for p in metric.forecast}) == 1  # no change projected
    assert any("did not beat the simple baseline" in e for e in metric.explanation)


def test_insufficient_strength_data_gives_no_prediction() -> None:
    few = fc.strength_metric(BENCH, "Bench Press", sessions(growing(4)), horizon=4)
    assert isinstance(few, str) and "at least 5" in few
    short = fc.strength_metric(BENCH, "Bench Press", sessions(growing(6), every_days=3), horizon=4)
    assert isinstance(short, str) and "span only 15 days" in short


def test_unsafe_projected_gains_are_capped() -> None:
    rapid = [50 * 1.10**i for i in range(8)]  # +10% per week: not sustainable
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(rapid), horizon=6)
    assert isinstance(metric, fc.Metric)
    last = metric.history[-1].value
    for h, point in enumerate(metric.forecast, start=1):
        assert point.value <= round(last * (1 + fc.MAX_WEEKLY_GAIN) ** h, 1) + 0.1
    assert any("capped" in e for e in metric.explanation)


def test_uncertainty_widens_with_horizon() -> None:
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(growing(10)), horizon=8)
    assert isinstance(metric, fc.Metric)
    widths = [p.high - p.low for p in metric.forecast]
    assert widths == sorted(widths) and widths[-1] > widths[0]
    assert all(p.low <= p.value <= p.high for p in metric.forecast)


def data(
    dates: list[date], sets: list[fc.LoggedSet] | None = None, **plan: object
) -> fc.MemberData:
    return fc.MemberData(dates, sets or [], **plan)  # type: ignore[arg-type]


def test_no_or_little_history_is_reported_not_predicted() -> None:
    empty = fc.predict(data([]), today=TODAY, horizon_weeks=4)
    assert empty.consistency is None and empty.volume is None and empty.strength == []
    assert len(empty.insufficient) == 2
    recent = fc.predict(
        data([TODAY - timedelta(days=d) for d in (3, 10)]), today=TODAY, horizon_weeks=4
    )
    assert recent.consistency is None and "2 workout(s)" in recent.insufficient[0]


def test_irregular_history_uses_real_zeros_and_complete_weeks_only() -> None:
    # Training in weeks 0,1,3,4,6,7,8 (gaps in weeks 2 and 5), plus one in the current week.
    first = date(2026, 9, 28)  # Monday
    weeks_trained = [0, 1, 3, 4, 6, 7, 8]
    dates = [first + timedelta(weeks=w, days=d) for w in weeks_trained for d in (0, 2)]
    dates.append(TODAY)  # current, incomplete week: excluded
    result = fc.predict(
        data(dates, plan_goal="general_fitness", plan_days_per_week=3), today=TODAY, horizon_weeks=4
    )
    assert result.consistency is not None
    values = [p.value for p in result.consistency.history]
    assert values[0] == 2 and values[2] == 0 and values[5] == 0  # gaps are zeros
    assert result.consistency.history[0].period == first  # nothing before the first workout
    assert result.consistency.history[-1].period < TODAY - timedelta(days=TODAY.weekday())
    assert all(0 <= p.value <= 7 and p.low >= 0 for p in result.consistency.forecast)
    adherence = result.goal_progress[0]
    assert adherence.metric == "plan adherence" and adherence.target == 100.0
    assert result.volume is None and any("Volume" in r for r in result.insufficient)


def test_full_prediction_is_deterministic_and_explained() -> None:
    dates = [START + timedelta(weeks=w, days=d) for w in range(14) for d in (0, 3)]
    sets = sessions(growing(14), every_days=7)
    a = fc.predict(
        data(dates, sets, plan_goal="strength", plan_days_per_week=2), today=TODAY, horizon_weeks=4
    )
    b = fc.predict(
        data(dates, sets, plan_goal="strength", plan_days_per_week=2), today=TODAY, horizon_weeks=4
    )
    assert a == b
    assert a.consistency and a.volume and a.strength
    for metric in (a.consistency, a.volume, *a.strength):
        assert metric.validation.method.startswith("rolling-origin")
        assert metric.validation.points >= fc.MIN_VALIDATION
        assert metric.explanation and metric.supporting_data
        assert metric.confidence in ("low", "medium", "high")
    assert {g.metric for g in a.goal_progress} == {"plan adherence", "Bench Press - estimated 1RM"}
    assert "not guarantees" in a.disclaimer


def test_range_multiplier_is_wider_with_few_validation_errors() -> None:
    assert fc.t_quantile(2) == 3.078  # df=1: very few held-out errors -> much wider
    assert fc.t_quantile(6) == 1.476
    assert fc.t_quantile(500) == fc.Z_90
    values = [fc.t_quantile(n) for n in range(2, 40)]
    assert values == sorted(values, reverse=True)  # never narrower with fewer errors


def test_range_grows_with_sqrt_of_steps_and_is_not_called_calibrated() -> None:
    metric = fc.strength_metric(BENCH, "Bench Press", sessions(growing(10)), horizon=4)
    assert isinstance(metric, fc.Metric)
    widths = [p.high - p.low for p in metric.forecast]  # weekly sessions: 1 step per week
    assert abs(widths[3] / widths[0] - 2.0) < 0.05  # sqrt(4) / sqrt(1)
    method = metric.range_method
    assert "not a calibrated interval" in method and "80%" not in method
    assert f"{metric.validation.points} held-out" in method
