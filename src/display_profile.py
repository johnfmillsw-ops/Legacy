"""Owner-scoped profile metadata for page rendering only."""

from database import database_connection


def get_display_profile(
    profile_id,
    owner_id,
    *,
    validated=False,
    count_entries=False,
):

    with database_connection() as conn:
        with conn.cursor() as cur:

            if validated:

                cur.execute("""
                    SELECT
                        id,
                        owner_id,
                        display_name,
                        profile_data -> 'meta' AS meta,
                        COALESCE(
                            profile_data -> 'consent',
                            '{}'::jsonb
                        ) AS consent,
                        CASE
                            WHEN NOT %s THEN NULL
                            WHEN profile_data -> 'entries' IS NULL
                                THEN 0
                            WHEN jsonb_typeof(
                                profile_data -> 'entries'
                            ) = 'array'
                                THEN jsonb_array_length(
                                    profile_data -> 'entries'
                                )
                            ELSE NULL
                        END AS entry_count
                    FROM profiles
                    WHERE id = %s
                      AND owner_id = %s
                """, (
                    count_entries,
                    profile_id,
                    owner_id,
                ))

            else:

                cur.execute("""
                    SELECT
                        id,
                        owner_id,
                        display_name
                    FROM profiles
                    WHERE id = %s
                      AND owner_id = %s
                """, (
                    profile_id,
                    owner_id,
                ))

            return cur.fetchone()
