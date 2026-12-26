"""Conservative same-answer deduplication for new philosopher memory proposals.

No model calls, modifications to previous memories, or changes to scoring.
A duplicate requires the same assertion, category, interpretation and date,
exact human-answer identity, and quotations where one contains the other.
"""
from philosopher_learning_context import normalize, load_document_context


def assertion_key(item):
    return (
        normalize(str(item["memory_text"])).casefold(),
        item.get("category"),
        item.get("interpretation_type"),
        str(item.get("event_date") or "").strip(),
    )


def evidence_key(item, context):
    excerpt = normalize(item.get("source_excerpt") or "")
    if not excerpt:
        return None
    matches = {
        part["answer_sequence"]
        for part in context["human_evidence"]
        if excerpt in normalize(part["text"])
    }
    # Ambiguous repeated quotations cannot establish the same answer.
    if len(matches) != 1:
        return None
    return assertion_key(item), next(iter(matches)), excerpt


def redundant(left, right):
    if left is None or right is None or left[:2] != right[:2]:
        return False
    return left[2] in right[2] or right[2] in left[2]


def deduplicate_batches(batches):
    """Prefer the fuller exact quotation before saving any new entry evidence.

    Operates only on contextual batches from one authorized document, retaining
    original chunk IDs, order and progress for all processed chunks.
    """
    candidates = [
        (i, j, evidence_key(item, chunk["philosopher_learning_context"]))
        for i, (chunk, proposals) in enumerate(batches)
        for j, item in enumerate(proposals)
    ]
    retained = []
    discarded = set()
    for i, j, key in sorted(candidates, key=lambda x: (
        -len(x[2][2]) if x[2] is not None else 0, x[0], x[1]
    )):
        if any(redundant(key, previous) for previous in retained):
            discarded.add((i, j))
        else:
            retained.append(key)
    return [
        (chunk, [item for j, item in enumerate(proposals) if (i, j) not in discarded])
        for i, (chunk, proposals) in enumerate(batches)
    ]


def filter_saved_duplicates(cursor, profile_id, owner_id, document_id,
                            chunk, proposals, current_context):
    """Recheck existing same-document evidence under the caller's profile lock.

    Covers interrupted extractions or concurrent invocations without rewriting
    a previous record. Do not read other documents or infer duplicate semantics.
    """
    keys = [evidence_key(item, current_context) for item in proposals]
    wanted = {key[0] for key in keys if key is not None}
    if not wanted:
        return proposals

    cursor.execute("""
        SELECT m.memory_text, m.source_excerpt, m.category,
               m.interpretation_type, m.event_date, m.source_chunk_id,
               c.chunk_index, c.chunk_text, d.metadata
        FROM structured_memories m
        JOIN knowledge_chunks c
          ON c.id = m.source_chunk_id AND c.document_id = m.source_document_id
        JOIN knowledge_documents d
          ON d.id = m.source_document_id AND d.profile_id = m.profile_id
        WHERE m.profile_id = %s AND m.source_document_id = %s
    """, (profile_id, document_id))

    contexts = {chunk["chunk_id"]: current_context}
    transcripts = {}
    prior = []
    for row in cursor.fetchall():
        if assertion_key(row) not in wanted:
            continue
        cid = row["source_chunk_id"]
        if cid not in contexts:
            contexts[cid] = load_document_context(
                cursor, profile_id, owner_id, row["metadata"] or {},
                row["chunk_index"], row["chunk_text"], transcripts
            )
        context = contexts[cid]
        if context is not None:
            prior.append(evidence_key(row, context))

    return [item for item, key in zip(proposals, keys)
            if not any(redundant(key, existing) for existing in prior)]
