"""Read-only display adapter for the Home identity card."""

from math import floor, isfinite
from page_performance import page_timing

CORE_KEYS = (
    "openness",
    "conscientiousness",
    "extraversion",
    "agreeableness",
    "emotional_stability",
)


def load_home_iq(profile_id, owner_id):
    from cognitive_preferences import get_preferences
    from cognitive_batch_scoring import (
        load_and_average_for_profile,
        experimental_iq,
    )

    preferences = get_preferences(profile_id, owner_id)

    if preferences.get("display_on_home") is not True:
        return None

    averaged = load_and_average_for_profile(
        profile_id,
        owner_id,
    )

    if not averaged or not averaged.get("batch_count"):
        return None

    # Same existing score function as /api/cognitive/batch-progress.
    score = experimental_iq(averaged["weighted"])

    if not isfinite(score):
        return None

    # Match Math.round on the Cognitive Assessment page.
    return floor(score + 0.5)


def load_home_traits(profile_id, owner_id):
    from personality_unified_storage import get_unified_personality

    unified = get_unified_personality(profile_id, owner_id)
    scores = unified.get("scores", {})

    return {
        key: scores.get(key, {}).get("score")
        for key in CORE_KEYS
    }


def build_home_identity_display(profile_id, owner_id, logger):
    display = {
        "iq": None,
        "traits": {},
    }

    try:
        with page_timing("home_iq"):
            display["iq"] = load_home_iq(profile_id, owner_id)
    except Exception as error:
        logger.warning(
            "Home cognitive display unavailable: %s",
            type(error).__name__,
        )

    try:
        with page_timing("home_traits"):
            display["traits"] = load_home_traits(profile_id, owner_id)
    except Exception as error:
        logger.warning(
            "Home personality display unavailable: %s",
            type(error).__name__,
        )

    return display
