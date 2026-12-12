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


def prepare_friend_guidance_context(
    viewer_id,
    friend_id,
    question,
):
    """Assemble temporary context for the existing Guidance engine."""

    from database import database_connection
    from friend_guidance_consent import load_guidance_accounts
    from friend_guidance_identity import (
        load_friend_personality_context,
        load_friend_cognitive_context,
    )

    if not isinstance(question, str):
        raise ValueError("A question is required.")

    question = question.strip()

    if not question or len(question) > 4000:
        raise ValueError("Invalid question length.")

    def authorized_accounts():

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

                return accounts

    accounts = authorized_accounts()

    personality = load_friend_personality_context(
        viewer_id,
        friend_id,
    )

    # Cognitive and personality models remain independent
    # architectural inputs to the same Guidance intelligence.
    cognitive = load_friend_cognitive_context(
        viewer_id,
        friend_id,
    )

    evidence = load_shared_guidance_context(
        viewer_id,
        friend_id,
        question,
    )

    current = authorized_accounts()

    if current != accounts:
        raise PermissionError(
            "Friend Guidance authorization changed."
        )

    identity_context = personality

    return {
        "subject_name": accounts["author"],
        "question": question,
        "baseline_principles": [],
        "evidence": evidence,
        "profile": {
            "guidance_perspective": (
                accounts["guidance_perspective"]
            ),
            "entries": [],
        },
        "identity_context": identity_context,
        "cognitive_context": cognitive,
    }


def generate_friend_guidance_response(
    viewer_id,
    friend_id,
    question,
):
    """Use the existing Guidance engine for an authorized visitor.

    Visitor conversations do not modify the account holder's
    memories, personality, or cognitive assessments.
    """

    from llm import generate_guidance_llm

    context = prepare_friend_guidance_context(
        viewer_id,
        friend_id,
        question,
    )

    answer = generate_guidance_llm(
        subject_name=context["subject_name"],
        question=context["question"],
        baseline_principles=context["baseline_principles"],
        evidence=context["evidence"],
        profile=context["profile"],
        identity_context=context["identity_context"],
        cognitive_context=context["cognitive_context"],
        action_handler=None,
    )

    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError(
            "Guidance returned an empty response."
        )

    return {
        "answer": answer.strip(),
        "subject_name": context["subject_name"],
        "evidence_count": len(context["evidence"]),
    }
