"""Lightweight account-level Guidance preferences.

Preference changes do not synchronize knowledge,
generate embeddings, or invoke personality processing.
"""

from database import database_connection


VALID_PERSPECTIVES = (
    "first_person",
    "third_person",
)


def set_guidance_perspective(
    owner_id,
    profile_id,
    perspective,
):

    if perspective not in VALID_PERSPECTIVES:
        raise ValueError(
            "Invalid Guidance perspective."
        )

    if not owner_id or not profile_id:
        raise PermissionError(
            "Profile access denied."
        )

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                UPDATE profiles
                SET profile_data = jsonb_set(
                    profile_data,
                    '{guidance_perspective}',
                    to_jsonb(%s::text),
                    TRUE
                )
                WHERE id = %s
                  AND owner_id = %s
                  AND jsonb_typeof(profile_data) = 'object'
                  AND profile_data -> 'meta' ->> 'owner_id' = %s
                  AND profile_data -> 'meta' ->> 'profile_id' = %s
                RETURNING id
                """,
                (
                    perspective,
                    profile_id,
                    owner_id,
                    owner_id,
                    profile_id,
                ),
            )

            if cursor.fetchone() is None:
                raise PermissionError(
                    "Profile access denied."
                )

    return perspective
