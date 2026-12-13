def prepare_friend_guidance_context(
    viewer_id,
    friend_id,
    question,
    conversation_history=None,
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

    retrieval_query = build_conversation_retrieval_query(
        question,
        conversation_history,
    )

    # Friends see the full memory bank still in the AI model.
    # Owner retrieval already excludes anything restricted
    # via allow_ai_processing / ai_preference.
    from guidance import (
        retrieve_document_evidence,
        retrieve_approved_memories,
    )

    document_evidence = retrieve_document_evidence(
        profile_id=accounts["owner_profile_id"],
        owner_id=friend_id,
        question=retrieval_query,
        limit=5,
    )

    approved_memories = retrieve_approved_memories(
        profile_id=accounts["owner_profile_id"],
        owner_id=friend_id,
        question=retrieval_query,
        limit=5,
    )

    evidence = approved_memories + document_evidence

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