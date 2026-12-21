"""Authorized evidence adapter for unified Legacy Guidance.

No AI requests, memory ingestion, or personality updates.
"""


def format_shared_guidance_evidence(records, owner_id):
    """Convert authorized shared records to existing Guidance format."""

    evidence = []
    seen = set()

    for record in records:

        if not isinstance(record, dict):
            continue

        if record.get("owner_id") != owner_id:
            continue

        if not record.get("source_references"):
            continue

        source_type = record.get("source_type")
        source_id = record.get("source_id")

        if not source_type or not source_id:
            continue

        key = (source_type, source_id)

        if key in seen:
            continue

        content = str(
            record.get("excerpt") or ""
        ).strip()

        if not content:
            continue

        title = str(
            record.get("title") or "Untitled memory"
        ).strip()

        author = str(
            record.get("author") or "Account holder"
        ).strip()

        event_date = record.get("event_date")
        recorded_date = record.get("recorded_date")

        attribution = [
            title,
            f"Recorded by: {author}",
        ]

        if event_date:
            attribution.append(
                f"Event date: {event_date}"
            )

        if recorded_date:
            attribution.append(
                f"Recorded date: {recorded_date}"
            )

        evidence.append({
            "category": "document_evidence",
            "prompt": " | ".join(attribution),
            "answer": content[:1600],
            "source_type": source_type,
            "source_id": source_id,
        })

        seen.add(key)

    return evidence[:8]


def load_shared_guidance_context(
    viewer_id,
    friend_id,
    question,
):
    """Retrieve authorized memories for temporary Guidance use."""

    from friend_guidance_authorization import (
        prepare_authorized_guidance_evidence,
    )

    records = prepare_authorized_guidance_evidence(
        viewer_id,
        friend_id,
        question,
        limit=8,
    )

    return format_shared_guidance_evidence(
        records,
        friend_id,
    )


def build_conversation_retrieval_query(
    question,
    conversation_history=None,
):
    """Supplement ambiguous follow-ups with recent topics."""

    import re

    from friend_guidance_retrieval import query_terms

    question = question.strip()
    current_terms = query_terms(question)

    reference_words = {
        "it", "that", "this", "they", "them",
        "those", "these", "he", "she", "there",
    }

    words = set(
        re.findall(r"[a-z0-9]+", question.lower())
    )

    needs_context = (
        len(current_terms) <= 2
        or bool(words & reference_words)
    )

    if not needs_context or not conversation_history:
        return question

    previous_topics = []

    for exchange in conversation_history[-2:]:

        if not isinstance(exchange, dict):
            continue

        previous_question = exchange.get("question")

        if isinstance(previous_question, str):
            previous_question = previous_question.strip()

            if previous_question:
                previous_topics.append(
                    previous_question[:500]
                )

    if not previous_topics:
        return question

    return (
        question
        + " "
        + " ".join(previous_topics)
    )[:4000]


def load_authorized_friend_profile(viewer_id, friend_id):
    """Read the same account profile used by Owner Guidance, after authorization."""
    from database import database_connection
    from friend_guidance_consent import load_guidance_accounts

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            accounts = load_guidance_accounts(cursor, viewer_id, friend_id)
            if accounts is None:
                raise PermissionError("Friend Guidance is not authorized.")

            cursor.execute("""
                SELECT profile_data
                FROM profiles
                WHERE id = %s AND owner_id = %s
            """, (accounts["owner_profile_id"], friend_id))
            row = cursor.fetchone()
            profile = row["profile_data"] if row else None
            if not isinstance(profile, dict) or not profile:
                raise RuntimeError("Profile data unavailable.")
            meta = profile.get("meta", {})
            if (
                not isinstance(meta, dict)
                or meta.get("owner_id") != friend_id
                or meta.get("profile_id") != accounts["owner_profile_id"]
            ):
                raise PermissionError("Profile identity mismatch.")

    return accounts, profile


def generate_friend_guidance_response(
    viewer_id,
    friend_id,
    question,
    conversation_history=None,
):
    """Run Owner Guidance with visitor perspective and no account actions."""
    from guidance import generate_guidance_response
    from database import database_connection
    from friend_guidance_consent import load_guidance_accounts

    if not isinstance(question, str):
        raise ValueError("A question is required.")
    question = question.strip()
    if not question or len(question) > 4000:
        raise ValueError("Invalid question length.")

    accounts, profile = load_authorized_friend_profile(viewer_id, friend_id)
    generated = generate_guidance_response(
        profile=profile,
        question=question,
        k=3,
        profile_id=accounts["owner_profile_id"],
        owner_id=friend_id,
        conversation_history=conversation_history,
        visitor_id=viewer_id,
    )

    # Retain the existing authorization check before returning any answer.
    # This adapter never writes the profile or persists retrieved evidence.
    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            current = load_guidance_accounts(cursor, viewer_id, friend_id)
            if current != accounts:
                raise PermissionError("Friend Guidance authorization changed.")

    answer = generated.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("Guidance returned an empty response.")

    return {
        "answer": answer.strip(),
        "subject_name": accounts["author"],
        "evidence_count": generated["evidence_count"],
    }
