"""Read-only retrieval of shared journal evidence.

Original records remain in their owner's account.
Retrieved evidence is temporary and is never added
to a recipient's personality or knowledge database.
"""

from database import database_connection

from journal_shares_db import SHARED_JOURNAL_ACCESS

from shared_journal_collections import (
    resolve_collection,
)

from friend_guidance_retrieval import (
    query_terms,
    relevance_score,
)


def relevant_excerpt(content, terms, limit=1600):
    """Select a bounded passage near relevant text."""

    content = str(content or "").strip()

    if len(content) <= limit:
        return content

    lowered = content.lower()

    positions = [
        lowered.find(term)
        for term in terms
        if term in lowered
    ]

    if not positions:
        return content[:limit]

    start = max(0, min(positions) - 300)

    return content[start:start + limit]


def retrieve_shared_journal_evidence(
    viewer_id,
    friend_id,
    question,
    limit=5,
):
    """Search published entries and collected originals."""

    if not viewer_id or not friend_id:
        raise ValueError("Account identifiers required.")

    if viewer_id == friend_id:
        return []

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Limit must be between 1 and 10.")

    terms = query_terms(question)

    if not terms:
        return []

    candidates = {}

    def add_candidate(
        journal,
        source_type,
        source_id,
        reference_id,
        title,
        content,
        event_date,
        recorded_date,
        scope,
    ):

        content = str(content or "").strip()

        if not content:
            return

        title = title or "Untitled memory"

        score = relevance_score(
            terms, title, content
        )

        if score <= 0:
            return

        key = (
            journal["owner_id"],
            source_type,
            source_id,
        )

        if key in candidates:
            return

        candidates[key] = {
            "source_scope": scope,
            "source_type": source_type,
            "source_id": source_id,
            "reference_id": reference_id,
            "journal_id": journal["journal_id"],
            "journal_title": journal["journal_title"],
            "owner_id": journal["owner_id"],
            "author": journal["author"],
            "title": title,
            "excerpt": relevant_excerpt(
                content, terms
            ),
            "event_date": event_date,
            "recorded_date": recorded_date,
            "relevance_score": score,
        }

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            cursor.execute(
                f"""
                SELECT
                    j.id AS journal_id,
                    j.title AS journal_title,
                    j.profile_id,
                    p.owner_id,
                    p.display_name AS author,
                    c.id AS collection_id
                FROM journal_shares s
                JOIN journals j
                  ON j.id = s.journal_id
                JOIN profiles p
                  ON p.id = j.profile_id
                LEFT JOIN memory_collections c
                  ON c.native_journal_id = j.id
                 AND c.profile_id = j.profile_id
                 AND c.collection_type = 'journal'
                WHERE {SHARED_JOURNAL_ACCESS}
                ORDER BY s.shared_utc DESC, j.id
                LIMIT 50
                """,
                (viewer_id, friend_id),
            )

            journals = cursor.fetchall()
            from recall_store import shared_masks
            restrictions=shared_masks(cursor,friend_id)
            journals=[j for j in journals if not any(j["journal_id"] in m.journals for m in restrictions)]

            if not journals:
                return []

            journal_lookup = {
                j["journal_id"]: j
                for j in journals
            }

            cursor.execute("""
                SELECT
                    id,
                    journal_id,
                    title,
                    content,
                    entry_date,
                    created_utc
                FROM legacy30_entries
                WHERE journal_id = ANY(%s)
                  AND status = 'published'
                ORDER BY created_utc DESC, id
                LIMIT 1000
            """, (
                list(journal_lookup),
            ))

            entries = cursor.fetchall()

            for entry in entries:
                if any(entry["id"] in m.entries for m in restrictions):
                    continue

                add_candidate(
                    journal_lookup[entry["journal_id"]],
                    "journal_entry",
                    entry["id"],
                    entry["id"],
                    entry["title"],
                    entry["content"],
                    entry["entry_date"],
                    entry["created_utc"],
                    "shared_journal_entry",
                )

            for journal in journals:

                if not journal["collection_id"]:
                    continue

                originals, _ = resolve_collection(
                    cursor, journal
                )

                for original in originals:

                    add_candidate(
                        journal,
                        original["source_type"],
                        original["source_id"],
                        original["id"],
                        original["title"],
                        original["content"],
                        original.get("event_date"),
                        original.get("recorded_date"),
                        "shared_journal_collection",
                    )

    ranked = sorted(
        candidates.values(),
        key=lambda item: (
            -item["relevance_score"],
            item["source_type"],
            item["source_id"],
        ),
    )

    return ranked[:limit]
