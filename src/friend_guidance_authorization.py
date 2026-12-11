"""Final authorization boundary for Friend Guidance.

No external AI calls, database writes, memory ingestion,
or personality processing occur inside this module.
"""

from database import database_connection

from friend_guidance_consent import (
    load_guidance_accounts,
    source_ai_allowed,
)

from friend_guidance_evidence import (
    retrieve_friend_guidance_evidence,
)

from friend_guidance_retrieval import query_terms

from memory_shares_db import SHARED_MEMORY_ACCESS

from shared_memory_sources import resolve_memory_source

from shared_journal_collections import (
    load_shared_collection,
    resolve_collection,
)

from friend_guidance_journals import relevant_excerpt


def revalidate_reference(
    cursor,
    viewer_id,
    friend_id,
    profile_id,
    evidence,
    reference,
    collection_cache,
):

    scope = reference.get("scope")
    source_type = evidence["source_type"]
    source_id = evidence["source_id"]

    if scope == "shared_memory":

        cursor.execute(
            f"""
            SELECT s.id
            FROM memory_shares s
            WHERE {SHARED_MEMORY_ACCESS}
              AND s.id = %s
              AND s.profile_id = %s
              AND s.source_type = %s
              AND s.source_id = %s
            """,
            (
                viewer_id,
                friend_id,
                reference.get("share_id"),
                profile_id,
                source_type,
                source_id,
            ),
        )

        if cursor.fetchone() is None:
            return None

        return resolve_memory_source(
            cursor,
            friend_id,
            profile_id,
            source_type,
            source_id,
        )

    if scope not in (
        "shared_journal_entry",
        "shared_journal_collection",
    ):
        return None

    journal_id = reference.get("journal_id")

    if not journal_id:
        return None

    if journal_id not in collection_cache:

        collection = load_shared_collection(
            cursor,
            viewer_id,
            friend_id,
            journal_id,
        )

        if (
            collection is None
            or collection["profile_id"] != profile_id
        ):
            collection_cache[journal_id] = None

        else:
            collection_cache[journal_id] = {
                "collection": collection,
                "originals": None,
            }

    cached = collection_cache[journal_id]

    if cached is None:
        return None

    if scope == "shared_journal_entry":

        if source_type != "journal_entry":
            return None

        source = resolve_memory_source(
            cursor,
            friend_id,
            profile_id,
            source_type,
            source_id,
        )

        if (
            source is None
            or source.get("journal_id") != journal_id
        ):
            return None

        return source

    if cached["originals"] is None:

        originals, _ = resolve_collection(
            cursor,
            cached["collection"],
        )

        cached["originals"] = {
            (
                item["source_type"],
                item["source_id"],
                item["id"],
            ): item
            for item in originals
        }

    return cached["originals"].get((
        source_type,
        source_id,
        reference.get("reference_id"),
    ))


def prepare_authorized_guidance_evidence(
    viewer_id,
    friend_id,
    question,
    limit=8,
):
    """Return freshly authorized, temporary evidence."""

    terms = query_terms(question)

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Invalid evidence limit.")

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

    candidates = retrieve_friend_guidance_evidence(
        viewer_id,
        friend_id,
        question,
        limit=10,
    )

    authorized = []
    collection_cache = {}

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if accounts is None:
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

            profile_id = accounts["owner_profile_id"]

            for candidate in candidates:

                if candidate["owner_id"] != friend_id:
                    continue

                if not source_ai_allowed(
                    cursor,
                    friend_id,
                    profile_id,
                    candidate["source_type"],
                    candidate["source_id"],
                ):
                    continue

                valid_references = []
                fresh_source = None

                for reference in candidate[
                    "source_references"
                ]:

                    source = revalidate_reference(
                        cursor,
                        viewer_id,
                        friend_id,
                        profile_id,
                        candidate,
                        reference,
                        collection_cache,
                    )

                    if source is None:
                        continue

                    valid_references.append(reference)

                    if fresh_source is None:
                        fresh_source = source

                if fresh_source is None:
                    continue

                content = str(
                    fresh_source.get("content") or ""
                ).strip()

                if not content:
                    continue

                from friend_guidance_retrieval import (
                    relevance_score,
                )

                title = (
                    fresh_source.get("title")
                    or "Untitled memory"
                )

                score = relevance_score(
                    terms, title, content
                )

                if score <= 0:
                    continue

                authorized.append({
                    "owner_id": friend_id,
                    "author": accounts["author"],
                    "source_type": candidate["source_type"],
                    "source_id": candidate["source_id"],
                    "title": title,
                    "excerpt": relevant_excerpt(
                        content, terms
                    ),
                    "event_date": fresh_source.get(
                        "event_date"
                    ),
                    "recorded_date": fresh_source.get(
                        "recorded_date"
                    ),
                    "source_references": valid_references,
                    "relevance_score": score,
                })

    authorized.sort(
        key=lambda item: (
            -item["relevance_score"],
            item["source_type"],
            item["source_id"],
        )
    )

    return authorized[:limit]
