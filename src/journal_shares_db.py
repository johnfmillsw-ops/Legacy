from database import database_connection


# --------------------------------------------------
# Share a journal with an accepted friend
# --------------------------------------------------

def share_journal(owner_id, profile_id, journal_id, recipient_id):

    if owner_id == recipient_id:
        raise ValueError("Cannot share a journal with yourself.")

    with database_connection() as conn:
        with conn.cursor() as cur:

            from recall_store import load
            if journal_id in load(cur,owner_id,profile_id).journals:
                raise PermissionError("Recall is off for this journal.")
            # Serialize sharing against friendship removal.
            cur.execute(
                """
                SELECT id
                FROM friendships
                WHERE status = 'accepted'
                  AND (
                      (requester_id = %s AND recipient_id = %s)
                      OR
                      (recipient_id = %s AND requester_id = %s)
                  )
                FOR UPDATE
                """,
                (
                    owner_id,
                    recipient_id,
                    owner_id,
                    recipient_id,
                ),
            )

            if cur.fetchone() is None:
                raise PermissionError(
                    "Journal sharing unavailable."
                )

            cur.execute(
                """
                INSERT INTO journal_shares (
                    journal_id,
                    recipient_id
                )
                SELECT j.id, %s
                FROM journals j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.id = %s
                  AND p.id = %s
                  AND p.owner_id = %s
                  AND EXISTS (
                      SELECT 1
                      FROM friendships f
                      WHERE f.status = 'accepted'
                        AND (
                            (f.requester_id = %s
                             AND f.recipient_id = %s)
                            OR
                            (f.recipient_id = %s
                             AND f.requester_id = %s)
                        )
                  )
                ON CONFLICT (journal_id, recipient_id)
                DO UPDATE SET
                    shared_utc = journal_shares.shared_utc
                RETURNING journal_id, recipient_id, shared_utc
                """,
                (
                    recipient_id,
                    journal_id,
                    profile_id,
                    owner_id,
                    owner_id,
                    recipient_id,
                    owner_id,
                    recipient_id,
                ),
            )

            result = cur.fetchone()

            if result is None:
                raise PermissionError("Journal sharing unavailable.")

            return result


# --------------------------------------------------
# Revoke journal sharing
# --------------------------------------------------

def revoke_journal_share(
    owner_id, profile_id, journal_id, recipient_id
):

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                DELETE FROM journal_shares s
                USING journals j, profiles p
                WHERE s.journal_id = j.id
                  AND j.profile_id = p.id
                  AND j.id = %s
                  AND p.id = %s
                  AND p.owner_id = %s
                  AND s.recipient_id = %s
                RETURNING s.journal_id
                """,
                (
                    journal_id,
                    profile_id,
                    owner_id,
                    recipient_id,
                ),
            )

            return cur.fetchone() is not None


# --------------------------------------------------
# List recipients of an owned journal
# --------------------------------------------------

def list_journal_shares(
    owner_id, profile_id, journal_id,
    limit=25, offset=0
):

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT
                    s.recipient_id,
                    s.shared_utc,
                    COALESCE(
                        recipient.display_name,
                        'Legacy member'
                    ) AS display_name
                FROM journal_shares s
                JOIN journals j ON j.id = s.journal_id
                JOIN profiles p ON p.id = j.profile_id
                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = s.recipient_id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) recipient ON TRUE
                WHERE j.id = %s
                  AND p.id = %s
                  AND p.owner_id = %s
                ORDER BY s.shared_utc DESC, s.recipient_id
                LIMIT %s OFFSET %s
                """,
                (
                    journal_id,
                    profile_id,
                    owner_id,
                    limit + 1,
                    offset,
                ),
            )

            rows = cur.fetchall()

            return {
                "items": rows[:limit],
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
            }


# --------------------------------------------------
# Retrieve a friend's shared journal library
# --------------------------------------------------

def list_shared_journals(
    viewer_id, friend_id, limit=25, offset=0
):

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as conn:
        with conn.cursor() as cur:
            from recall_store import shared_masks
            blocked=shared_masks(cur,friend_id)
            books=list({k for m in blocked for k in m.journals})
            pages=list({k for m in blocked for k in m.entries})
            cur.execute(
                """
                SELECT
                    j.id,
                    j.title,
                    j.subtitle,
                    j.design,
                    j.created_utc,
                    j.updated_utc,
                    p.display_name AS author,
                    s.shared_utc
                FROM journal_shares s
                JOIN journals j ON j.id = s.journal_id
                JOIN profiles p ON p.id = j.profile_id
                WHERE s.recipient_id = %s
                  AND p.owner_id = %s
                  AND EXISTS (
                      SELECT 1
                      FROM friendships f
                      WHERE f.status = 'accepted'
                        AND (
                            (f.requester_id = %s
                             AND f.recipient_id = %s)
                            OR
                            (f.recipient_id = %s
                             AND f.requester_id = %s)
                        )
                  )
                  AND NOT (j.id=ANY(%s::text[]))
                ORDER BY s.shared_utc DESC, j.id
                LIMIT %s OFFSET %s
                """,
                (
                    viewer_id,
                    friend_id,
                    viewer_id,
                    friend_id,
                    viewer_id,
                    friend_id, books,
                    limit + 1,
                    offset,
                ),
            )

            rows = cur.fetchall()

            return {
                "items": rows[:limit],
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
            }


# --------------------------------------------------
# Shared journal access condition
# --------------------------------------------------

SHARED_JOURNAL_ACCESS = """
    s.recipient_id = %s
    AND p.owner_id = %s
    AND EXISTS (
        SELECT 1
        FROM friendships f
        WHERE f.status = 'accepted'
          AND (
              (f.requester_id = s.recipient_id
               AND f.recipient_id = p.owner_id)
              OR
              (f.recipient_id = s.recipient_id
               AND f.requester_id = p.owner_id)
          )
    )
"""


# --------------------------------------------------
# Open a shared journal
# --------------------------------------------------

def get_shared_journal(viewer_id, friend_id, journal_id):

    with database_connection() as conn:
        with conn.cursor() as cur:
            from recall_store import shared_masks
            blocked=shared_masks(cur,friend_id)
            books=list({k for m in blocked for k in m.journals})
            pages=list({k for m in blocked for k in m.entries})
            cur.execute(
                f"""
                SELECT
                    j.id,
                    j.title,
                    j.subtitle,
                    j.design,
                    j.created_utc,
                    j.updated_utc,
                    p.display_name AS author,
                    s.shared_utc
                FROM journal_shares s
                JOIN journals j ON j.id = s.journal_id
                JOIN profiles p ON p.id = j.profile_id
                WHERE {SHARED_JOURNAL_ACCESS}
                  AND j.id = %s AND NOT (j.id=ANY(%s::text[]))
                """,
                (viewer_id, friend_id, journal_id, books),
            )

            return cur.fetchone()


# --------------------------------------------------
# Paginated published entries
# --------------------------------------------------

def list_shared_journal_entries(
    viewer_id, friend_id, journal_id,
    limit=25, offset=0
):

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as conn:
        with conn.cursor() as cur:
            from recall_store import shared_masks
            blocked=shared_masks(cur,friend_id)
            books=list({k for m in blocked for k in m.journals})
            pages=list({k for m in blocked for k in m.entries})
            cur.execute(
                f"""
                SELECT
                    e.id,
                    e.journal_id,
                    e.title,
                    e.entry_date,
                    e.published_utc,
                    p.display_name AS author,
                    LEFT(e.content, 240) AS preview
                FROM journal_shares s
                JOIN journals j ON j.id = s.journal_id
                JOIN profiles p ON p.id = j.profile_id
                JOIN legacy30_entries e
                    ON e.journal_id = j.id
                WHERE {SHARED_JOURNAL_ACCESS}
                  AND j.id = %s
                  AND e.status = 'published' AND NOT (e.id=ANY(%s::text[]))
                ORDER BY
                    e.entry_date DESC,
                    e.created_utc DESC,
                    e.id DESC
                LIMIT %s OFFSET %s
                """,
                (
                    viewer_id,
                    friend_id,
                    journal_id, pages,
                    limit + 1,
                    offset,
                ),
            )

            rows = cur.fetchall()

            return {
                "items": rows[:limit],
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
            }


# --------------------------------------------------
# Read an individual published entry
# --------------------------------------------------

def get_shared_journal_entry(
    viewer_id, friend_id, journal_id, entry_id
):

    with database_connection() as conn:
        with conn.cursor() as cur:
            from recall_store import shared_masks
            blocked=shared_masks(cur,friend_id)
            books=list({k for m in blocked for k in m.journals})
            pages=list({k for m in blocked for k in m.entries})
            cur.execute(
                f"""
                SELECT
                    e.id,
                    e.journal_id,
                    e.title,
                    e.content,
                    e.entry_date,
                    e.published_utc,
                    p.display_name AS author,
                    j.title AS journal_title
                FROM journal_shares s
                JOIN journals j ON j.id = s.journal_id
                JOIN profiles p ON p.id = j.profile_id
                JOIN legacy30_entries e
                    ON e.journal_id = j.id
                WHERE {SHARED_JOURNAL_ACCESS}
                  AND j.id = %s
                  AND e.id = %s
                  AND e.status = 'published' AND NOT (e.id=ANY(%s::text[]))
                """,
                (
                    viewer_id,
                    friend_id,
                    journal_id,
                    entry_id, pages,
                ),
            )

            return cur.fetchone()
