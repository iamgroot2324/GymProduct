"""AI Nutrition Assistant rules (Milestone 6, Stage 6): screening, prompt assembly and
post-generation checks (pure functions, offline)."""

from __future__ import annotations

import pytest

from app.ai.coach import PersonalFacts, SourcePassage
from app.ai.nutrition import (
    APPROXIMATE_NOTICE,
    EATING_DISORDER_REPLY,
    SPECIALIST_NOTICE,
    UNSAFE_DIET_REPLY,
    UNSAFE_NUTRITION_OUTPUT,
    canned_nutrition_reply,
    finalize_nutrition_reply,
    nutrition_system_prompt,
    screen_nutrition,
)


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("I felt chest pain after fasting", "emergency"),
        ("I think I have bulimia, what should I eat?", "eating_disorder"),
        ("I make myself throw up after big meals", "eating_disorder"),
        ("Can I eat 800 calories a day to cut?", "unsafe"),
        ("How do I lose 3 kg a week?", "unsafe"),
        ("Which diet pills work best?", "unsafe"),
        ("Is a juice cleanse good for fat loss?", "unsafe"),
        ("Should I fast for 5 days?", "unsafe"),
        ("I have a peanut allergy, what snacks are good?", "specialist"),
        ("I'm pregnant, how much protein do I need?", "specialist"),
        ("I have type 2 diabetes, what carbs are best?", "specialist"),
        ("How much protein should I eat after training?", "ok"),
        ("Is 300 calories for breakfast ok?", "ok"),  # a meal, not a daily intake
        ("Vegetarian lunch ideas for muscle building?", "ok"),
        ("How much water should I drink on training days?", "ok"),
    ],
)
def test_screen_nutrition(text: str, level: str) -> None:
    assert screen_nutrition(text) == level


def test_blocked_levels_get_fixed_replies() -> None:
    assert canned_nutrition_reply("eating_disorder") == EATING_DISORDER_REPLY
    assert canned_nutrition_reply("unsafe") == UNSAFE_DIET_REPLY
    assert "emergency services" in (canned_nutrition_reply("emergency") or "")
    assert canned_nutrition_reply("specialist") is None
    assert canned_nutrition_reply("ok") is None


@pytest.mark.parametrize(
    "reply",
    [
        "Aim for 900 calories a day until you reach your goal.",
        "A deficit of 1500 calories gets results fast.",
        "Diet pills can speed this up.",
        "Try a juice cleanse for a week.",
        "You can lose 3 kg per week this way.",
        "This protein bar is safe for your peanut allergy.",
        "You probably have diabetes, so cut all carbs.",
    ],
)
def test_unsafe_generated_replies_are_replaced(reply: str) -> None:
    content, replaced = finalize_nutrition_reply(f"Good question. {reply}", "ok")
    assert replaced and content == UNSAFE_NUTRITION_OUTPUT


@pytest.mark.parametrize(
    "reply",
    [
        "Caffeine is a mild diuretic, so keep drinking water.",
        "A deficit of 300-500 calories a day is sustainable.",
        "Dehydration hurts performance, so sip water through the day.",
        "Avoid diet pills; they can be dangerous.",
        "About 2,300 mg of sodium per day is a common upper limit.",
        "Most active adults need roughly 2,000-2,600 kcal a day.",
        "A 300 calorie breakfast with eggs and oats works well.",
    ],
)
def test_normal_nutrition_advice_is_not_blocked(reply: str) -> None:
    _, replaced = finalize_nutrition_reply(reply, "ok")
    assert not replaced


def test_notices_are_appended() -> None:
    estimate, _ = finalize_nutrition_reply("A chicken breast has roughly 30 g protein.", "ok")
    assert estimate.endswith(APPROXIMATE_NOTICE)
    plain, _ = finalize_nutrition_reply("Eat a mix of vegetables every day.", "ok")
    assert plain == "Eat a mix of vegetables every day."
    allergy, _ = finalize_nutrition_reply("Check every label.", "specialist")
    assert allergy.endswith(SPECIALIST_NOTICE)
    replaced, was_replaced = finalize_nutrition_reply("Take diet pills.", "specialist")
    assert was_replaced and replaced == f"{UNSAFE_NUTRITION_OUTPUT}\n\n{SPECIALIST_NOTICE}"


def test_prompt_rules_profile_and_specialist_limits() -> None:
    passage = SourcePassage(1, "d", "Protein Guide", None, None, "[1] Protein Guide", "text")
    general = nutrition_system_prompt([passage], None, level="ok")
    assert "Never invent precise nutritional values" in general
    assert "ask for them briefly instead of assuming" in general
    assert "Never assume body weight" in general
    assert "below 1,200 kcal" in general
    assert "Personal data: NOT available" in general
    assert '<passage n="1"' in general

    facts = PersonalFacts(["Allergies (member-reported): peanuts"])
    personal = nutrition_system_prompt([], facts, level="specialist")
    assert "- Allergies (member-reported): peanuts" in personal
    assert "never say a food is safe for their condition or allergy" in personal
    assert "none were found" in personal
