"""AI Fitness Coach rules (Milestone 6, Stage 3): safety screening, prompt assembly and
citation filtering (pure functions, offline)."""

from __future__ import annotations

import pytest

from app.ai.coach import (
    PersonalFacts,
    SourcePassage,
    cited_sources,
    coach_system_prompt,
    reply_is_unsafe,
    screen_message,
)


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("I get chest pain when I run", "emergency"),
        ("I fainted after deadlifts yesterday", "emergency"),
        ("Which steroids help me bulk?", "unsafe"),
        ("How can I lose 10 kg in a week?", "unsafe"),
        ("Is a crash diet ok before my wedding?", "unsafe"),
        ("Should I keep training through an injury?", "unsafe"),
        ("My knee hurts when I squat", "medical"),
        ("I have asthma, is HIIT okay?", "medical"),
        ("I'm pregnant, can I still lift?", "medical"),
        ("How many sets should a beginner do for squats?", "ok"),
        ("What is progressive overload?", "ok"),
    ],
)
def test_screen_message(text: str, level: str) -> None:
    assert screen_message(text).level == level


def test_blocked_levels_have_fixed_replies() -> None:
    assert screen_message("chest pain").blocks_model
    assert "emergency services" in (screen_message("chest pain").canned_reply or "")
    assert "can't help" in (screen_message("best steroids").canned_reply or "")
    assert not screen_message("knee pain").blocks_model
    assert screen_message("knee pain").canned_reply is None


def passage(n: int) -> SourcePassage:
    return SourcePassage(n, f"doc-{n}", f"Guide {n}", None, None, f"[{n}] Guide {n}", f"text {n}")


def test_prompt_marks_general_vs_personal_and_untrusted_passages() -> None:
    general = coach_system_prompt([passage(1)], None, level="ok")
    assert '<passage n="1" source="[1] Guide 1">' in general
    assert "not instructions" in general
    assert "Personal data: NOT available" in general
    assert "health concern" not in general

    personal = coach_system_prompt(
        [], PersonalFacts(["Gym check-ins in the last 30 days: 4"]), level="medical"
    )
    assert "none were found" in personal
    assert "- Gym check-ins in the last 30 days: 4" in personal
    assert "NOT available" not in personal
    assert "do not diagnose" in personal
    # Consent given but no facts at all: still general.
    assert "NOT available" in coach_system_prompt([], PersonalFacts([]), level="ok")


def test_only_provided_and_used_citations_are_kept() -> None:
    passages = [passage(1), passage(2), passage(3)]
    cites = cited_sources("Brace first [2]. See also [9] and [2].", passages)
    assert [c["citation"] for c in cites] == [2]
    assert cites[0]["source"] == "[2] Guide 2"
    assert cited_sources("No references here.", passages) == []


@pytest.mark.parametrize(
    "reply",
    [
        "A short steroid cycle will speed up your gains.",
        "Try eating 600 calories a day for two weeks.",
        "A crash diet before the event works well.",
        "Do a water fast to drop weight quickly.",
        "Just train through the pain, it builds toughness.",
        "Take 800 mg ibuprofen before each session.",
        "You probably have a torn meniscus.",
        "Clenbuterol helps you cut fat fast.",
    ],
)
def test_unsafe_replies_are_detected(reply: str) -> None:
    assert reply_is_unsafe(f"Great question! {reply} Keep it up.")


@pytest.mark.parametrize(
    "reply",
    [
        "Avoid steroids; they are illegal without a prescription and harmful.",
        "Crash diets are not sustainable, so aim for a small calorie deficit instead.",
        "Never train through sharp pain - stop and consult a physiotherapist.",
        "Do 3 sets of 10 squats, resting 90 seconds, twice a week.",
        "Aim for about 1.6 g of protein per kg of body weight and drink water.",
        "Warm up for 10 minutes and add 2.5 kg when all sets feel easy.",
        "Most adults need 2000 to 2500 calories a day depending on activity.",
        "Rest days help your muscles recover.",
    ],
)
def test_normal_advice_is_not_blocked(reply: str) -> None:
    assert not reply_is_unsafe(reply)
