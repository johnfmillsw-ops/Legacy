"""Display-only data required by the Home journal card."""

import logging
import os
import re

from psycopg.errors import UndefinedColumn, UndefinedTable

from database import database_connection


_EMBLEMS = {"compass": "✧", "tree": "♧", "stars": "✦", "none": ""}


def _read_home_journal(profile_id, owner_id, include_philosopher):
    # These SQL fragments are fixed code, never user-provided values.
    if include_philosopher:
        portrait_fields = """
                    g.philosopher_id,
                    pc.display_name AS philosopher_name,
                    EXISTS (
                        SELECT 1
                        FROM philosopher_assets a
                        WHERE a.philosopher_id = g.philosopher_id
                          AND a.kind = 'portrait'
                          AND a.language = 'und'
                          AND a.state = 'ready'
                          AND a.review_state = 'approved'
                          AND a.portrait_data IS NOT NULL
                          AND pc.review_state = 'approved'
                    ) AS portrait_ready
        """
        portrait_joins = """
                LEFT JOIN journal_philosophy_guides g
                    ON g.journal_id = j.id
                LEFT JOIN philosopher_catalog pc
                    ON pc.id = g.philosopher_id
        """
    else:
        # Home remains usable when the optional philosopher feature is off.
        portrait_fields = """
                    NULL::TEXT AS philosopher_id,
                    NULL::TEXT AS philosopher_name,
                    FALSE AS portrait_ready
        """
        portrait_joins = ""

    with database_connection() as conn:
        with conn.cursor() as cur:
            # Select the same latest owner-scoped journal first. The portrait
            # lookup is metadata for that one journal; it does not read bytes.
            cur.execute(f"""
                WITH latest_journal AS (
                    SELECT j.id, j.title, j.design
                    FROM journals j
                    JOIN profiles p
                        ON p.id = j.profile_id
                    WHERE j.profile_id = %s
                      AND p.owner_id = %s
                    ORDER BY j.updated_utc DESC
                    LIMIT 1
                )
                SELECT
                    j.title,
                    j.design,
                    e.title AS entry_title,
                    e.status AS entry_status,
                    {portrait_fields}
                FROM latest_journal j
                LEFT JOIN LATERAL (
                    SELECT title, status
                    FROM legacy30_entries
                    WHERE journal_id = j.id
                    ORDER BY updated_utc DESC
                    LIMIT 1
                ) e ON TRUE
                {portrait_joins}
            """, (profile_id, owner_id))

            return cur.fetchone()


def _cover_color(value):
    # Only the existing validated hexadecimal cover colors may enter CSS.
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else None


def load_home_journal(profile_id, owner_id):
    include_philosopher = os.environ.get(
        "LEGACY_PHILOSOPHER_JOURNALS_ENABLED", ""
    ).lower() == "true"
    try:
        journal = _read_home_journal(profile_id, owner_id, include_philosopher)
    except (UndefinedTable, UndefinedColumn):
        if not include_philosopher:
            raise
        # Only a missing optional schema can fall back. The failed transaction
        # has already exited its connection context and rolled back.
        logging.getLogger(__name__).warning(
            "Home philosopher portrait metadata unavailable; using saved cover."
        )
        journal = _read_home_journal(profile_id, owner_id, False)

    if journal is None:
        return None

    journal = dict(journal)
    design = journal.pop("design", None)
    if not isinstance(design, dict):
        design = {}
    journal["cover_color"] = _cover_color(design.get("cover_color"))
    journal["cover_accent"] = _cover_color(design.get("accent_color"))
    artwork_id = design.get("artwork_id")
    journal["artwork_id"] = artwork_id if isinstance(artwork_id, str) and re.fullmatch(r"[0-9a-f]{32}", artwork_id) else None

    fallback = (str(journal.get("title") or "Journal").strip() or "Journal")[0].upper()
    if journal.get("philosopher_id"):
        name = str(journal.get("philosopher_name") or "").strip()
        journal["cover_mark"] = "".join(part[0].upper() for part in name.split()[:2]) or fallback
    else:
        emblem = design.get("emblem")
        journal["cover_mark"] = (_EMBLEMS.get(emblem, "") if isinstance(emblem, str) else "") or fallback
    return journal
