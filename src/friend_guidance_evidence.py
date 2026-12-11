"""Unified, temporary evidence retrieval for Friend Guidance.

Shared evidence is never ingested into either account's
knowledge database or personality model.
"""

from friend_guidance_retrieval import (
    retrieve_shared_memory_evidence,
    query_terms,
)

from friend_guidance_journals import (
    retrieve_shared_journal_evidence,
)


def merge_shared_evidence(
    individual,
    journals,
    limit=8,
):
    """Deduplicate exact original source identities."""

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Limit must be between 1 and 10.")

    unique = {}

    for candidate in list(individual) + list(journals):

        key = (
            candidate["owner_id"],
            candidate["source_type"],
            candidate["source_id"],
        )

        reference = {
            "scope": candidate["source_scope"],
            "share_id": candidate.get("share_id"),
            "journal_id": candidate.get("journal_id"),
            "journal_title": candidate.get("journal_title"),
            "reference_id": candidate.get("reference_id"),
        }

        existing = unique.get(key)

        if existing is None:

            item = dict(candidate)

            item["source_references"] = [reference]

            unique[key] = item

            continue

        references = existing["source_references"]

        if reference not in references:
            references.append(reference)

        if (
            candidate["relevance_score"]
            > existing["relevance_score"]
            or (
                candidate["relevance_score"]
                == existing["relevance_score"]
                and candidate["source_scope"]
                == "shared_journal_collection"
            )
        ):

            replacement = dict(candidate)

            replacement["source_references"] = references

            unique[key] = replacement

    ranked = sorted(
        unique.values(),
        key=lambda item: (
            -item["relevance_score"],
            item["source_type"],
            item["source_id"],
        ),
    )

    return ranked[:limit]


def retrieve_friend_guidance_evidence(
    viewer_id,
    friend_id,
    question,
    limit=8,
):
    """Retrieve relevant evidence from both shared libraries."""

    if not viewer_id or not friend_id:
        raise ValueError("Account identifiers required.")

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Limit must be between 1 and 10.")

    if viewer_id == friend_id:
        return []

    if not query_terms(question):
        return []

    individual = retrieve_shared_memory_evidence(
        viewer_id,
        friend_id,
        question,
        limit=10,
    )

    journals = retrieve_shared_journal_evidence(
        viewer_id,
        friend_id,
        question,
        limit=10,
    )

    return merge_shared_evidence(
        individual,
        journals,
        limit=limit,
    )
