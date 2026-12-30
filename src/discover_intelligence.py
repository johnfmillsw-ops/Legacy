"""Consume existing Legacy intelligence for Discover."""

from discover_storage import discover_connection


MAX_GUIDANCE_RECORDS = 30
MAX_KNOWLEDGE_RECORDS = 100


def load_profile(profile_id, owner_id):

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT profile_data
                FROM profiles
                WHERE id = %s
                  AND owner_id = %s
                """,
                (profile_id, owner_id),
            )

            row = cur.fetchone()

            if row is None:
                raise PermissionError("Profile not found.")

            return row["profile_data"] or {}


def load_personality(profile_id, owner_id):

    from personality_view import build_personality_view

    return build_personality_view(
        profile_id,
        owner_id,
    )


def load_cognition(profile, profile_id, owner_id):

    from cognitive_model_context import (
        build_cognitive_model_context,
    )

    from cognitive_batch_scoring import (
        load_and_average_for_profile,
    )

    from cognitive_preferences import read_preferences

    context = build_cognitive_model_context(
        profile,
        profile_id,
        owner_id,
    )

    consent = profile.get("consent") or {}

    batch = None

    with discover_connection() as conn:
        with conn.cursor() as cur:
            preferences = read_preferences(
                cur,
                profile_id,
            )

    if (
        consent.get("has_consent") is True
        and preferences.get(
            "model_integration_enabled"
        ) is True
        and preferences.get("model_consent_utc")
        is not None
    ):
        batch = load_and_average_for_profile(
            profile_id,
            owner_id,
        )

    return {
        "cognitive_context": context,
        "experimental_batch_results": batch,
    }


def load_guidance(profile_id, owner_id):

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT
                    LEFT(j.question, 2000) AS question,
                    LEFT(j.answer, 4000) AS answer,
                    j.completed_utc
                FROM guidance_jobs j
                JOIN profiles p
                  ON p.id = j.profile_id
                WHERE j.profile_id = %s
                  AND j.owner_id = %s
                  AND p.owner_id = %s
                  AND j.friend_id IS NULL
                  AND j.status = 'completed'
                  AND j.answer IS NOT NULL
                ORDER BY j.completed_utc DESC NULLS LAST
                LIMIT %s
                """,
                (
                    profile_id,
                    owner_id,
                    owner_id,
                    MAX_GUIDANCE_RECORDS,
                ),
            )

            return [
                dict(row)
                for row in cur.fetchall()
            ]


def load_knowledge(profile_id, owner_id):

    from psychological_processing import (
        authorized_memories,
    )

    with discover_connection() as conn:
        with conn.cursor() as cur:

            rows = authorized_memories(
                cur,
                profile_id,
                owner_id,
                pending_only=False,
            )

            return [
                {
                    "category": row["category"],
                    "memory_text": (
                        row["memory_text"] or ""
                    )[:2000],
                    "interpretation_type": (
                        row["interpretation_type"]
                    ),
                }
                for row in rows[-MAX_KNOWLEDGE_RECORDS:]
            ]


def build_discover_intelligence(profile_id, owner_id):

    profile = load_profile(profile_id, owner_id)

    context = {
        "personality": None,
        "cognition": None,
        "guidance": None,
        "knowledge": None,
        "unavailable": {},
    }

    loaders = {
        "personality": lambda: load_personality(
            profile_id, owner_id
        ),
        # Cognition reserved for future integration.
        # Enable after the cognitive system is completed.
        "guidance": lambda: load_guidance(
            profile_id, owner_id
        ),
        "knowledge": lambda: load_knowledge(
            profile_id, owner_id
        ),
    }

    from recall_store import current
    if current(owner_id,profile_id):
        # Previously generated narrative inputs may mention a blocked event.
        context["unavailable"]["recall"]="Access restricted"
        return context
    for name, loader in loaders.items():

        try:
            context[name] = loader()

        except Exception as exc:
            context["unavailable"][name] = (
                type(exc).__name__
            )

    return context
