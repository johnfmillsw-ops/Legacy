
from __future__ import annotations

import os
import re

from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from database import database_connection
from page_performance import ai_turn, timed_call
from llm import generate_guidance_llm
from retrieval import search_knowledge


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by",
    "for", "from", "has", "have", "he", "her", "his", "i", "if",
    "in", "is", "it", "me", "my", "of", "on", "or", "our", "she",
    "so", "that", "their", "them", "then", "they", "this",
    "to", "was", "we", "were", "what", "when", "where", "which",
    "who", "why", "will", "with", "you", "your",
}

USE_LLM = os.getenv(
    "LEGACY_USE_LLM", "1"
).strip().lower() not in ("0", "false", "no")


def tokenize(text: str) -> List[str]:
    words = re.findall(
        r"[a-z0-9']+",
        str(text).lower(),
    )

    return [
        word for word in words
        if word not in STOPWORDS and len(word) > 1
    ]


def is_generated_entry(entry: Dict[str, Any]) -> bool:
    category = str(
        entry.get("category") or ""
    ).lower()

    tags = entry.get("tags") or []

    return (
        category in ("generated", "guidance_generated")
        or (
            isinstance(tags, list)
            and "generated" in [
                str(tag).lower() for tag in tags
            ]
        )
    )


def score_entry(
    query_tokens: List[str],
    entry: Dict[str, Any],
) -> int:
    tags = entry.get("tags") or []

    tag_text = (
        " ".join(str(tag) for tag in tags)
        if isinstance(tags, list)
        else ""
    )

    haystack = (
        f"{entry.get('prompt', '')} "
        f"{entry.get('answer', '')} "
        f"{tag_text}"
    )

    haystack_tokens = set(tokenize(haystack))

    return sum(
        1 for token in set(query_tokens)
        if token in haystack_tokens
    )


def top_k_relevant_entries(
    profile: Dict[str, Any],
    question: str,
    k: int = 3,
) -> List[Dict[str, Any]]:
    query_tokens = tokenize(question)

    scored: List[Tuple[int, Dict[str, Any]]] = []

    for entry in profile.get("entries", []):
        if is_generated_entry(entry):
            continue

        score = score_entry(
            query_tokens,
            entry,
        )

        if score > 0:
            scored.append((score, entry))

    scored.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    return [
        entry for _, entry in scored[:k]
    ]


def retrieve_document_evidence(
    profile_id: str,
    owner_id: str,
    question: str,
    limit: int = 5,
    *,
    audience=None,
) -> List[Dict[str, Any]]:
    results = search_knowledge(
        profile_id=profile_id,
        owner_id=owner_id,
        question=question,
        limit=limit,
        audience=audience,
    )

    evidence = []

    for result in results:
        evidence.append({
            "category": "document_evidence",
            "prompt": (
                f"Source: {result['title']} "
                f"(passage {result['chunk_index'] + 1})"
            ),
            "answer": result["text"],
            "tags": ["retrieved", "document"],
            "source_document_id": result["document_id"],
            "source_chunk_id": result["chunk_id"],
            "similarity": result["similarity"],
        })

    return evidence


def _rank_memories(rows, query_tokens):
    scored = []

    for memory in rows:
        memory_tokens = set(
            tokenize(memory["memory_text"])
        )

        category_tokens = set(
            tokenize(
                memory["category"].replace("_", " ")
            )
        )

        score = (
            2 * len(query_tokens & memory_tokens)
            + len(query_tokens & category_tokens)
        )

        if score > 0:
            scored.append((score, memory))

    scored.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    return scored


def retrieve_approved_memories(
    profile_id: str,
    owner_id: str,
    question: str,
    limit: int = 5,
    *,
    audience=None,
) -> List[Dict[str, Any]]:
    """
    Retrieve relevant, owner-approved memories.

    Pending and rejected memories are excluded.
    The database also verifies profile ownership.

    This is lexical relevance ranking for now.
    Document search retains its existing hybrid
    semantic and keyword retrieval.
    """

    if not profile_id or not owner_id:
        return []

    query_tokens = set(tokenize(question))

    if not query_tokens:
        return []

    with database_connection() as connection:
        with connection.cursor() as cursor:
            # Rank and hydrate within a single read-only snapshot. The final
            # recall revision guard still runs before calling the provider.
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            from recall_store import audience_mask
            block = audience_mask(cursor, owner_id, profile_id, audience)
            cursor.execute(
                """
                WITH owned AS MATERIALIZED (
                    SELECT id, profile_data @>
                        '{"consent":{"has_consent":true,"allow_remote_processing":true}}'::jsonb AS journal_ok
                    FROM profiles WHERE id=%s AND owner_id=%s
                )
                SELECT
                    m.id,
                    m.category,
                    m.memory_text,
                    m.interpretation_type,
                    m.event_date,
                    m.source_document_id,
                    m.source_chunk_id,
                    c.chunk_index AS chunk_index
                FROM legacy30_memories m
                JOIN owned p
                    ON p.id = m.profile_id
                LEFT JOIN legacy30_documents d
                    ON d.id = m.source_document_id
                   AND d.profile_id = m.profile_id
                LEFT JOIN legacy30_chunks c
                    ON c.id = m.source_chunk_id
                   AND c.document_id = d.id
                WHERE m.status = 'approved'
                  AND NOT (m.id=ANY(%s::text[]))
                  AND (m.source_document_id IS NULL OR NOT (m.source_document_id=ANY(%s::text[])))

                  -- Enforce written journal privacy.
                  AND (
                      COALESCE(
                          d.metadata ->> 'origin',
                          ''
                      ) <> 'written_journal'

                      OR EXISTS (
                          SELECT 1
                          FROM legacy30_entries e
                          JOIN journals j
                              ON j.id = e.journal_id

                          WHERE e.document_id = d.id
                            AND j.profile_id = m.profile_id

                            AND e.id = (
                                d.metadata
                                ->> 'journal_entry_id'
                            )

                            AND j.id = (
                                d.metadata
                                ->> 'journal_id'
                            )

                            AND e.status = 'published'
                            AND e.allow_ai_processing = TRUE

                            AND (
                                e.ai_preference = 'include'
                                OR (
                                    e.ai_preference = 'inherit'
                                    AND j.ai_default_enabled = TRUE
                                )
                            )

                            AND p.journal_ok
                      )
                  )
                ORDER BY m.updated_utc DESC, m.id
                LIMIT 1000
                """,
                (
                    profile_id,
                    owner_id,
                    list(block.memories), list(block.documents),
                ),
            )

            rows = cursor.fetchall()

            scored = _rank_memories(rows, query_tokens)[:limit]
            if scored:
                # Only final matches need the encrypted quotation and title.
                cursor.execute("""
                    SELECT m.id, m.source_excerpt, d.title AS document_title
                    FROM legacy30_memories m
                    JOIN profiles p ON p.id=m.profile_id
                    LEFT JOIN legacy30_documents d
                        ON d.id=m.source_document_id AND d.profile_id=m.profile_id
                    WHERE m.profile_id=%s AND p.owner_id=%s
                      AND m.status='approved' AND m.id=ANY(%s::text[])
                """, (profile_id, owner_id, [row["id"] for _, row in scored]))
                details = {row["id"]: row for row in cursor.fetchall()}
                for _, memory in scored:
                    memory.update(details[memory["id"]])

    evidence = []

    for score, memory in scored:
        document_title = (
            memory["document_title"]
            or "Original source"
        )

        passage_number = memory["chunk_index"]

        if passage_number is not None:
            source_label = (
                f"{document_title}, "
                f"passage {passage_number + 1}"
            )
        else:
            source_label = document_title

        interpretation = memory[
            "interpretation_type"
        ]

        if interpretation == "inferred":
            evidence_type = (
                "OWNER-APPROVED INTERPRETATION. "
                "Present as an interpretation, "
                "not an established fact."
            )
        else:
            evidence_type = (
                "OWNER-APPROVED EXPLICIT MEMORY. "
                "Treat as a statement supported "
                "by the person's recorded history, "
                "not independent verification."
            )

        answer = (
            f"{evidence_type}\n"
            f"Memory: {memory['memory_text']}\n"
            f"Supporting quotation: "
            f"{memory['source_excerpt'] or 'Not available'}\n"
            f"Source: {source_label}"
        )

        if memory["event_date"]:
            answer += (
                f"\nRecorded event date: "
                f"{memory['event_date']}"
            )

        evidence.append({
            "category": "approved_memory",
            "prompt": (
                f"Approved {memory['category']} "
                f"memory ({interpretation})"
            ),
            "answer": answer,
            "tags": [
                "approved",
                "structured_memory",
                interpretation,
            ],
            "memory_id": memory["id"],
            "source_document_id": (
                memory["source_document_id"]
            ),
            "source_chunk_id": (
                memory["source_chunk_id"]
            ),
            "relevance_score": score,
        })

    return evidence


@ai_turn("guidance")
def generate_guidance_response(
    profile: Dict[str, Any],
    question: str,
    k: int = 3,
    profile_id: str = None,
    owner_id: str = None,
    conversation_history=None,
    *,
    audience=None,
) -> Dict[str, Any]:
    from recall_store import current, safe_profile, trait_context, assert_current
    recall = current(owner_id, profile_id, audience=audience) if owner_id and profile_id else None
    if recall:
        profile = safe_profile(profile)
        conversation_history = None
    subject = profile.get(
        "subject", {}
    ).get("display_name", "Unknown")

    # The same follow-up query helper already used by Friend Guidance.
    # Only ambiguous follow-ups receive prior-topic context. The current
    # question stays intact for generation and any explicitly requested action.
    from owner_guidance_conversation import format_owner_conversation_context

    retrieval_question = question
    if conversation_history:
        from friend_guidance_context import build_conversation_retrieval_query

        retrieval_question = build_conversation_retrieval_query(
            question, conversation_history,
        )

    conversation_context = format_owner_conversation_context(
        conversation_history,
    )

    # Source 1: Existing interview and profile entries.
    selected = top_k_relevant_entries(
        profile,
        retrieval_question,
        k=k,
    )

    # Source 2: Existing hybrid document retrieval.
    document_evidence = []

    # Source 3: Relevant approved structured memories.
    approved_memories = []

    if profile_id and owner_id:
        document_evidence = timed_call(
            "documents", retrieve_document_evidence,
            profile_id=profile_id,
            owner_id=owner_id,
            question=retrieval_question,
            limit=5,
            audience=audience,
        )

        approved_memories = timed_call(
            "memories", retrieve_approved_memories,
            profile_id=profile_id,
            owner_id=owner_id,
            question=retrieval_question,
            limit=5,
            audience=audience,
        )

    # Approved memories are placed first so the
    # model sees the owner's curated knowledge.
    # Original document passages remain available
    # for detailed evidence and context.
    evidence = (
        approved_memories
        + document_evidence
        + selected
    )

    principles = profile.get(
        "guidance_principles", []
    )

    if not isinstance(principles, list):
        principles = []

    action_result = None

    if USE_LLM:

        from cognitive_model_context import (
            build_cognitive_model_context,
            format_cognitive_model_context,
        )

        cognitive_context = build_cognitive_model_context(
            profile=profile,
            profile_id=profile_id,
            owner_id=owner_id,
        )

        cognitive_text = format_cognitive_model_context(
            cognitive_context
        )

        personality_text = ""

        consent = profile.get("consent") or {}

        if (
            profile_id
            and owner_id
            and consent.get("has_consent") is True
            and consent.get("allow_remote_processing") is True
        ):

            from personality_view import build_personality_view
            from friend_guidance_identity import (
                format_personality_context,
            )

            if recall:
                personality_text = timed_call("personality", trait_context, profile_id, owner_id)
            else:
                from recall_store import OWNER_CONTEXT
                view = build_personality_view
                if audience is OWNER_CONTEXT:
                    # Only the private owner can reuse their validated Identity view.
                    from identity_display_cache import read_identity_display
                    view = read_identity_display
                personality_text = format_personality_context(
                    timed_call("personality", view, profile_id, owner_id)
                )

        action_handler = None

        if profile_id and owner_id:

            def action_handler(plan):
                nonlocal action_result


                from memory_organization_service import (
                    execute_memory_action,
                )

                arguments = {
                    "scope": plan.scope,
                    "destinations": [
                        {
                            "type": destination.type,
                            "name": destination.name or "",
                        }
                        for destination in plan.destinations
                    ],
                }

                if any(
                    not destination.name
                    for destination in plan.destinations
                ):
                    return (
                        "What would you like me to name "
                        "the journal or archive?"
                    )

                result = execute_memory_action(
                    audience=audience,
                    owner_id=owner_id,
                    profile_id=profile_id,
                    function_name="organize_memories",
                    arguments=arguments,
                    original_instruction=question,
                )

                action_result = {
                    "type": "organize_memories",
                    "status": result["status"],
                    "collections": result["collections"],
                    "matched_items": result["matched_items"],
                }

                if result["status"] == "no_matches":
                    return (
                        "I searched your available memories "
                        "but couldn't identify matching "
                        "material for this collection."
                    )

                descriptions = []

                for collection in result["collections"]:
                    descriptions.append(
                        '{} "{}" — {} matching records, '
                        '{} newly added.'.format(
                            collection["type"].capitalize(),
                            collection["title"],
                            collection["matched"],
                            collection["added"],
                        )
                    )

                return (
                    "I've organized the matching memories "
                    "into the requested collections.\n\n"
                    + "\n".join(descriptions)
                )

        if recall is not None:
            assert_current(owner_id,profile_id,recall.rules.revision)
        response_text = timed_call(
            "model", generate_guidance_llm,
            subject_name=subject,
            question=question,
            baseline_principles=principles,
            evidence=evidence,
            profile=profile,
            cognitive_context=cognitive_text,
            action_handler=action_handler,
            identity_context=personality_text,
            conversation_context=conversation_context,
            communication_perspective="second_person",
        )

        if not response_text:
            response_text = (
                "I couldn't generate a response right now."
            )

    else:
        if evidence:
            response_text = (
                "Relevant captured insights:\n\n"
                + "\n\n".join(
                    str(item.get("answer", ""))
                    for item in evidence
                )
            )
        else:
            response_text = (
                "Not enough relevant information yet."
            )

    if recall is not None:
        assert_current(owner_id,profile_id,recall.rules.revision)
    return {
        "timestamp_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "category": "guidance_generated",
        "prompt": question,
        "answer": response_text,
        "action_result": action_result,
        "tags": ["generated", "guidance"],
        "evidence_count": len(evidence),
        "approved_memory_count": len(
            approved_memories
        ),
        "document_evidence_count": len(
            document_evidence
        ),
        "evidence": [],  # Avoid a second full raw copy of retrieved evidence in profiles.
    }
