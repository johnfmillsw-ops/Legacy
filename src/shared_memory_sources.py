"""Targeted, read-only source retrieval for memory sharing."""

SOURCE_QUERIES = {

    "structured_memory": """
        SELECT
            m.id,
            m.category AS title,
            m.memory_text AS content,
            m.event_date::text AS event_date,
            m.created_utc AS recorded_date,
            m.source_document_id,
            m.source_chunk_id
        FROM legacy30_memories m
        JOIN profiles p ON p.id = m.profile_id
        WHERE m.id = %s
          AND m.profile_id = %s
          AND p.owner_id = %s
          AND m.status = 'approved'
    """,

    "knowledge_entry": """
        SELECT
            k.id,
            k.prompt AS title,
            k.answer AS content,
            NULL::text AS event_date,
            k.created_utc AS recorded_date
        FROM knowledge_entries k
        JOIN profiles p ON p.id = k.profile_id
        WHERE k.id = %s
          AND k.profile_id = %s
          AND p.owner_id = %s
          AND k.source_type IS DISTINCT FROM 'ai_generated'
          AND k.category IS DISTINCT FROM 'guidance_generated'
          AND (
              k.metadata IS NULL
              OR k.metadata = '{}'::jsonb
              OR k.source_type = 'legacy_import'
          )
    """,

    "knowledge_document": """
        SELECT
            d.id,
            d.title,
            d.original_text AS content,
            NULL::text AS event_date,
            d.created_utc AS recorded_date,
            d.metadata
        FROM legacy30_documents d
        JOIN profiles p ON p.id = d.profile_id
        WHERE d.id = %s
          AND d.profile_id = %s
          AND p.owner_id = %s
    """,

    "journal_entry": """
        SELECT
            e.id,
            e.title,
            e.content,
            e.entry_date::text AS event_date,
            e.created_utc AS recorded_date,
            e.document_id,
            e.journal_id
        FROM legacy30_entries e
        JOIN journals j ON j.id = e.journal_id
        JOIN profiles p ON p.id = j.profile_id
        WHERE e.id = %s
          AND j.profile_id = %s
          AND p.owner_id = %s
          AND e.status = 'published'
    """,

    "voice_journal": """
        SELECT
            v.id,
            v.title,
            v.transcript AS content,
            NULL::text AS event_date,
            v.created_utc AS recorded_date,
            v.document_id
        FROM voice_journals v
        JOIN profiles p ON p.id = v.profile_id
        WHERE v.id = %s
          AND v.profile_id = %s
          AND p.owner_id = %s
          AND v.status IN ('approved', 'indexed')
    """,

    "archive_asset": """
        SELECT
            a.id,
            a.title,
            a.description AS content,
            a.event_date::text AS event_date,
            a.created_utc AS recorded_date
        FROM archive_assets a
        JOIN profiles p ON p.id = a.profile_id
        WHERE a.id = %s
          AND a.profile_id = %s
          AND p.owner_id = %s
    """,
}


def resolve_memory_source(
    cursor,
    owner_id,
    profile_id,
    source_type,
    source_id,
):
    """Resolve one original source without discovery or AI."""

    query = SOURCE_QUERIES.get(source_type)

    if query is None:
        return None

    cursor.execute(
        query,
        (source_id, profile_id, owner_id),
    )

    row = cursor.fetchone()

    if row is None:
        return None

    row = dict(row)
    from recall_store import load
    mask=load(cursor,owner_id,profile_id)
    if mask.reject(source_type,source_id,row.get("source_document_id")) or mask.rules.hit(row.get("title"),row.get("content")):
        return None

    # Derived documents must still have valid original sources.
    if source_type == "knowledge_document":

        metadata = row.get("metadata") or {}

        if metadata.get("origin") == "written_journal":

            parent = resolve_memory_source(
                cursor,
                owner_id,
                profile_id,
                "journal_entry",
                metadata.get("journal_entry_id"),
            )

            if (
                parent is None
                or parent.get("document_id") != source_id
                or parent.get("journal_id")
                    != metadata.get("journal_id")
            ):
                return None

        elif (
            metadata.get("voice_journal_id")
            or metadata.get("ingestion_method") == "voice_journal"
        ):

            parent = resolve_memory_source(
                cursor,
                owner_id,
                profile_id,
                "voice_journal",
                metadata.get("voice_journal_id"),
            )

            if (
                parent is None
                or parent.get("document_id") != source_id
                or metadata.get("user_approved") is not True
            ):
                return None

    if source_type == "structured_memory":

        document_id = row.get("source_document_id")
        chunk_id = row.get("source_chunk_id")

        if document_id:

            parent = resolve_memory_source(
                cursor,
                owner_id,
                profile_id,
                "knowledge_document",
                document_id,
            )

            if parent is None:
                return None

        if chunk_id:

            if not document_id:
                return None

            cursor.execute("""
                SELECT id
                FROM legacy30_chunks
                WHERE id = %s
                  AND document_id = %s
            """, (chunk_id, document_id))

            if cursor.fetchone() is None:
                return None

    content = row.get("content") or ""

    if not str(content).strip():
        return None

    row["source_type"] = source_type
    row["source_id"] = source_id
    row["title"] = row.get("title") or "Untitled memory"
    row["content"] = content

    return row
