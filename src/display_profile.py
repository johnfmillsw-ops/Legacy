"""Owner-scoped profile metadata for page rendering only."""

from flask import g, has_request_context
from psycopg.types.json import Jsonb

from database import database_connection


def consent_hint(profile_id, owner_id):
    """Only reuse a database result within this request, for this same row.

    The consuming SQL rechecks ownership and the exact PostgreSQL row version.
    A worker, a different account, or a changed row reads consent directly.
    """
    if profile_id is not None and has_request_context():
        cached = getattr(g, "_display_consent", None)
        if cached and cached[:2] == (profile_id, owner_id):
            return cached[2], Jsonb(cached[3])
    return None, None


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
                        row_version,
                        doc -> 'meta' AS meta,
                        COALESCE(
                            doc -> 'consent',
                            '{}'::jsonb
                        ) AS consent,
                        CASE
                            WHEN NOT %s THEN NULL
                            -- A missing key means zero. A present non-array
                            -- must return NULL to trigger existing validation.
                            WHEN jsonb_typeof(doc) = 'object' AND doc ? 'entries'
                            THEN jsonb_path_query_first(
                                doc, 'strict $.entries.size()', '{}'::jsonb, true
                            )::integer
                            ELSE 0
                        END AS entry_count
                    FROM (
                        -- An empty path reads the root JSONB value. Keep this
                        -- as a one-row subquery so PostgreSQL only unpacks a
                        -- large profile once, after the ownership check.
                        SELECT id, owner_id, display_name,
                               xmin::text || ':' || ctid::text AS row_version,
                               profile_data #> '{}'::text[] AS doc
                        FROM profiles
                        WHERE id = %s AND owner_id = %s
                        LIMIT 1
                    ) AS owned_profile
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

            row = cur.fetchone()
            if validated and row is not None:
                version = row.pop("row_version")
                consent = row["consent"]
                if has_request_context() and isinstance(consent, dict) and consent:
                    # Keep this independent of any caller edits to the returned record.
                    from copy import deepcopy
                    g._display_consent = (row["id"], row["owner_id"], version, deepcopy(consent))
            return row
