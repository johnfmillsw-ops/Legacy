"""Temporary identity context for unified Guidance.

Uses the account holder's existing personality model.
Does not create, train, or update a personality.
"""

from math import isfinite


def format_personality_context(personality):
    """Format the existing synthesized psychological identity."""

    if not isinstance(personality, dict):
        return ""

    if personality.get("status") == "private":
        return ""

    def clean(value, limit=1600):
        if not isinstance(value, str):
            return ""
        return value.strip()[:limit]

    def clean_list(value, limit=4):
        if not isinstance(value, list):
            return []
        return [
            item for item in (
                clean(value_item, 500)
                for value_item in value
            )
            if item
        ][:limit]

    lines = [
        "ACCOUNT HOLDER PERSONALITY CONTEXT",
        "",
        "Use the existing psychological identity to inform "
        "communication, reasoning and judgment.",
        "These are experimental psychological estimates, "
        "not clinical diagnoses.",
        "",
        "PERSONALITY TRAITS AND PSYCHOLOGICAL DRIVES",
        "",
    ]

    count = 0

    for group in personality.get("groups", []):

        for trait in group.get("traits", []):

            score = trait.get("score")

            if score is None or isinstance(score, bool):
                continue

            try:
                score = float(score)
            except (TypeError, ValueError, OverflowError):
                continue

            if not isfinite(score) or not 0 <= score <= 100:
                continue

            label = clean(trait.get("label"), 200)
            low = clean(trait.get("low"), 300)
            high = clean(trait.get("high"), 300)

            if not label:
                continue

            lines.append(f"- {label}: {score:.1f}/100")

            if low and high:
                lines.append(
                    f"  Scale: {low} to {high}."
                )

            interpretation = clean(
                trait.get("interpretation"), 1000
            )

            if interpretation:
                lines.append(
                    f"  Interpretation: {interpretation}"
                )

            patterns = clean_list(trait.get("patterns"))

            if patterns:
                lines.append(
                    "  Behavioral patterns: "
                    + "; ".join(patterns)
                )

            variations = clean_list(
                trait.get("variations")
            )

            if variations:
                lines.append(
                    "  Contextual variations: "
                    + "; ".join(variations)
                )

            limitations = clean(
                trait.get("limitations"), 500
            )

            if limitations:
                lines.append(
                    f"  Limitations: {limitations}"
                )

            count += 1

    formulations = []

    for item in personality.get("formulations", []):

        if not isinstance(item, dict):
            continue

        label = clean(item.get("label"), 200)

        if not label:
            label = clean(
                item.get("formulation_key"), 200
            ).replace("_", " ").title()

        interpretation = clean(
            item.get("interpretation"), 2000
        )

        if not label or not interpretation:
            continue

        formulations.append(
            f"- {label}: {interpretation}"
        )

        alternatives = clean_list(
            item.get("alternative_explanations")
        )

        if alternatives:
            formulations.append(
                "  Alternative explanations: "
                + "; ".join(alternatives)
            )

        count += 1

    if formulations:
        lines.extend([
            "",
            "DEEP PSYCHOLOGICAL FORMULATIONS",
            "",
        ])
        lines.extend(formulations)

    if count == 0:
        return ""

    lines.extend([
        "",
        "IDENTITY INTEGRATION REQUIREMENTS",
        "",
        "Integrate personality, character, psychological "
        "drives, beliefs, motivations and decision patterns.",
        "Consider what matters to the person and why.",
        "Apply these characteristics naturally alongside "
        "the cognitive model and authorized memories.",
        "Distinguish explicitly documented beliefs from "
        "inferred psychological interpretations.",
        "Do not turn generic principles into personal beliefs.",
        "Do not treat psychological hypotheses as facts.",
        "Respect contradictory evidence and contextual variation.",
        "Do not invent experiences or convictions.",
        "Do not recite private assessment scores or records.",
        "Do not reveal private events embedded in psychological "
        "interpretations unless independently authorized.",
        "Ground specific personal claims in authorized evidence.",
    ])

    return "\n".join(lines)


def load_friend_personality_context(viewer_id, friend_id):
    """Load authorized personality context without AI synthesis."""

    from database import database_connection
    from friend_guidance_consent import load_guidance_accounts
    from personality_view import build_personality_view

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("SET TRANSACTION READ ONLY")

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if accounts is None:
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

    personality = build_personality_view(
        accounts["owner_profile_id"],
        friend_id,
    )

    context = format_personality_context(personality)

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("SET TRANSACTION READ ONLY")

            current = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if current is None or current != accounts:
                raise PermissionError(
                    "Friend Guidance authorization changed."
                )

    return context


def load_friend_cognitive_context(viewer_id, friend_id):
    """Reuse the owner's authorized cognitive assessment."""

    from database import database_connection
    from friend_guidance_consent import load_guidance_accounts
    from cognitive_model_context import (
        build_cognitive_model_context,
        format_cognitive_model_context,
    )

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("SET TRANSACTION READ ONLY")

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if accounts is None:
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

            cursor.execute("""
                SELECT profile_data->'consent' AS consent
                FROM profiles
                WHERE id = %s
                  AND owner_id = %s
            """, (
                accounts["owner_profile_id"],
                friend_id,
            ))

            row = cursor.fetchone()

            if row is None:
                raise PermissionError(
                    "Account holder unavailable."
                )

            profile = {
                "consent": row["consent"] or {}
            }

    context = build_cognitive_model_context(
        profile,
        accounts["owner_profile_id"],
        friend_id,
    )

    if not context:
        return ""

    formatted = format_cognitive_model_context(context)

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("SET TRANSACTION READ ONLY")

            current = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if current is None or current != accounts:
                raise PermissionError(
                    "Friend Guidance authorization changed."
                )

            cursor.execute("""
                SELECT model_integration_enabled,
                       model_assessment_id,
                       model_consent_utc
                FROM cognitive_preferences
                WHERE profile_id = %s
            """, (
                accounts["owner_profile_id"],
            ))

            preference = cursor.fetchone()

            if (
                preference is None
                or preference["model_integration_enabled"]
                    is not True
                or preference["model_consent_utc"] is None
                or preference["model_assessment_id"]
                    != context["assessment_id"]
            ):
                return ""

    return formatted + (
        "\n\nVISITOR GUIDANCE REQUIREMENTS\n"
        "Use cognitive context to inform reasoning only.\n"
        "Do not disclose private assessment scores, "
        "test answers, or assessment records.\n"
        "Do not infer undocumented abilities or experiences."
    )
