"""Display-only data required by the Home journal card."""

from database import database_connection


def load_home_journal(profile_id, owner_id):
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    j.title,
                    e.title AS entry_title,
                    e.status AS entry_status
                FROM journals j
                JOIN profiles p
                    ON p.id = j.profile_id
                LEFT JOIN LATERAL (
                    SELECT title, status
                    FROM journal_entries
                    WHERE journal_id = j.id
                    ORDER BY updated_utc DESC
                    LIMIT 1
                ) e ON TRUE
                WHERE j.profile_id = %s
                  AND p.owner_id = %s
                ORDER BY j.updated_utc DESC
                LIMIT 1
            """, (profile_id, owner_id))

            return cur.fetchone()
