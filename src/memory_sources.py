"""Memory source adapters for organizational discovery."""

from memory_discovery import (
    MemoryCandidate,
    SourceReference,
    unique_candidates,
)

from psychological_processing import authorized_memories
from journal_privacy import (
    get_profile_consent,
    load_entries_privacy,
    entry_is_eligible,
)
from embeddings import is_eligible_entry


def verify_discovery_profile(cursor, request):
    """Verify ownership and existing processing consent."""

    cursor.execute("""
        SELECT id, owner_id, profile_data
        FROM profiles
        WHERE id = %s
          AND owner_id = %s
    """, (
        request.profile_id,
        request.owner_id,
    ))

    profile = cursor.fetchone()

    if profile is None:
        raise PermissionError("Profile access denied.")

    consent = get_profile_consent(profile)

    if not (
        consent.get("has_consent") is True
        and consent.get("allow_remote_processing") is True
    ):
        raise PermissionError("Processing consent required.")

    return profile


def load_structured_memories(cursor, request):
    """Enumerate approved memories without relevance limits."""

    rows = authorized_memories(
        cursor,
        request.profile_id,
        request.owner_id,
        pending_only=False,
    )

    for row in rows:

        yield MemoryCandidate(
            reference=SourceReference(
                "structured_memory",
                row["id"],
            ),
            profile_id=request.profile_id,
            text=row["memory_text"],
            title=row["category"],
            event_date=row["event_date"],
            parent_document_id=row["source_document_id"],
            source_chunk_id=row["source_chunk_id"],
        )


def load_knowledge_entries(cursor, request):
    """Enumerate eligible original knowledge entries."""

    cursor.execute("""
        SELECT
            k.id,
            k.profile_id,
            k.category,
            k.prompt,
            k.answer,
            k.tags,
            k.source_type,
            k.metadata,
            k.created_utc
        FROM knowledge_entries k
        JOIN profiles p
            ON p.id = k.profile_id
        WHERE k.profile_id = %s
          AND p.owner_id = %s
        ORDER BY k.created_utc, k.id
    """, (
        request.profile_id,
        request.owner_id,
    ))

    for row in cursor.fetchall():

        if not is_eligible_entry(dict(row)):
            continue

        metadata = row["metadata"] or {}

        # Exclude generated responses from original memories.
        if row["source_type"] == "ai_generated":
            continue

        if row["category"] == "guidance_generated":
            continue

        # Include verified legacy imports.
        # Other metadata-bearing sources require verification.
        if metadata and row["source_type"] != "legacy_import":
            continue

        yield MemoryCandidate(
            reference=SourceReference(
                "knowledge_entry",
                row["id"],
            ),
            profile_id=row["profile_id"],
            text=row["answer"],
            title=row["prompt"],
            recorded_date=(
                row["created_utc"].isoformat()
                if row["created_utc"]
                else None
            ),
        )


def load_written_journals(cursor, request):
    """Enumerate eligible original written journal entries."""

    cursor.execute("""
        SELECT
            e.id,
            e.journal_id,
            e.title,
            e.content,
            e.entry_date,
            e.created_utc,
            e.document_id,
            j.profile_id
        FROM legacy30_entries e
        JOIN journals j
            ON j.id = e.journal_id
        JOIN profiles p
            ON p.id = j.profile_id
        WHERE j.profile_id = %s
          AND p.owner_id = %s
          AND e.status = 'published'
        ORDER BY e.entry_date, e.id
    """, (
        request.profile_id,
        request.owner_id,
    ))

    rows = cursor.fetchall()

    privacy = load_entries_privacy(
        cursor,
        [row["id"] for row in rows],
        request.profile_id,
        request.owner_id,
        lock=False,
    )

    for row in rows:

        permission = privacy.get(row["id"])

        if not permission:
            continue

        if not entry_is_eligible(permission):
            continue

        if not permission["allow_ai_processing"]:
            continue

        yield MemoryCandidate(
            reference=SourceReference(
                "journal_entry",
                row["id"],
            ),
            profile_id=row["profile_id"],
            text=row["content"],
            title=row["title"],
            event_date=row["entry_date"].isoformat(),
            recorded_date=row["created_utc"].isoformat(),
            parent_document_id=row["document_id"],
            parent_journal_id=row["journal_id"],
        )


def load_voice_journals(cursor, request):
    """Enumerate user-approved voice transcripts."""

    cursor.execute("""
        SELECT
            v.id,
            v.profile_id,
            v.title,
            v.transcript,
            v.document_id,
            v.created_utc
        FROM voice_journals v
        JOIN profiles p ON p.id = v.profile_id
        WHERE v.profile_id = %s
          AND p.owner_id = %s
          AND v.status IN ('approved', 'indexed')
          AND BTRIM(COALESCE(v.transcript, '')) <> ''
        ORDER BY v.created_utc, v.id
    """, (
        request.profile_id,
        request.owner_id,
    ))

    for row in cursor.fetchall():

        yield MemoryCandidate(
            reference=SourceReference(
                "voice_journal", row["id"]
            ),
            profile_id=row["profile_id"],
            text=row["transcript"],
            title=row["title"],
            recorded_date=row["created_utc"].isoformat(),
            parent_document_id=row["document_id"],
        )


def load_documents_and_chunks(
    cursor, request, written, voice
):
    """Enumerate original documents and their passages."""

    written_by_id = {
        item.reference.source_id: item
        for item in written
    }

    voice_by_id = {
        item.reference.source_id: item
        for item in voice
    }

    cursor.execute("""
        SELECT
            d.id,
            d.profile_id,
            d.title,
            d.source_type,
            d.original_text,
            d.metadata,
            d.created_utc
        FROM legacy30_documents d
        JOIN profiles p ON p.id = d.profile_id
        WHERE d.profile_id = %s
          AND p.owner_id = %s
        ORDER BY d.created_utc, d.id
    """, (
        request.profile_id,
        request.owner_id,
    ))

    documents = {}

    for row in cursor.fetchall():

        metadata = row["metadata"] or {}
        parent = None

        if metadata.get("origin") == "written_journal":

            parent = written_by_id.get(
                metadata.get("journal_entry_id")
            )

            if parent is None:
                continue

            if parent.parent_document_id != row["id"]:
                continue

            if parent.parent_journal_id != metadata.get(
                "journal_id"
            ):
                continue

        elif (
            metadata.get("voice_journal_id")
            or metadata.get("ingestion_method") == "voice_journal"
        ):

            parent = voice_by_id.get(
                metadata.get("voice_journal_id")
            )

            if parent is None:
                continue

            if parent.parent_document_id != row["id"]:
                continue

            if metadata.get("user_approved") is not True:
                continue

        related = (
            (parent.reference,) if parent else ()
        )

        candidate = MemoryCandidate(
            reference=SourceReference(
                "knowledge_document", row["id"]
            ),
            profile_id=row["profile_id"],
            text=row["original_text"] or "",
            title=row["title"],
            event_date=parent.event_date if parent else None,
            recorded_date=(
                parent.recorded_date if parent
                else row["created_utc"].isoformat()
            ),
            parent_journal_id=(
                parent.parent_journal_id if parent else None
            ),
            related_sources=related,
        )

        documents[row["id"]] = candidate

        yield candidate

    if not documents:
        return

    cursor.execute("""
        SELECT
            c.id,
            c.document_id,
            c.chunk_text
        FROM legacy30_chunks c
        JOIN legacy30_documents d
            ON d.id = c.document_id
        JOIN profiles p ON p.id = d.profile_id
        WHERE d.profile_id = %s
          AND p.owner_id = %s
        ORDER BY c.document_id, c.chunk_index
    """, (
        request.profile_id,
        request.owner_id,
    ))

    for row in cursor.fetchall():

        parent = documents.get(row["document_id"])

        if parent is None:
            continue

        yield MemoryCandidate(
            reference=SourceReference(
                "knowledge_chunk", row["id"]
            ),
            profile_id=request.profile_id,
            text=row["chunk_text"],
            title=parent.title,
            event_date=parent.event_date,
            recorded_date=parent.recorded_date,
            parent_document_id=row["document_id"],
            parent_journal_id=parent.parent_journal_id,
            related_sources=(
                (parent.reference,)
                + parent.related_sources
            ),
        )


def load_archive_assets(cursor, request):
    """Discover archive assets using descriptive metadata."""

    cursor.execute("""
        SELECT
            a.id,
            a.profile_id,
            a.title,
            a.description,
            a.event_date,
            a.location,
            a.people,
            a.created_utc
        FROM archive_assets a
        JOIN profiles p ON p.id = a.profile_id
        WHERE a.profile_id = %s
          AND p.owner_id = %s
        ORDER BY a.created_utc, a.id
    """, (
        request.profile_id,
        request.owner_id,
    ))

    for row in cursor.fetchall():

        text = "\\n".join(
            str(row[key])
            for key in (
                "title",
                "description",
                "location",
                "people",
            )
            if row[key]
        )

        yield MemoryCandidate(
            reference=SourceReference(
                "archive_asset", row["id"]
            ),
            profile_id=row["profile_id"],
            text=text,
            title=row["title"],
            event_date=row["event_date"],
            recorded_date=row["created_utc"].isoformat(),
        )


def enforce_source_authorization(candidates, profile_id):
    """Prevent derived records bypassing source eligibility."""

    candidates = unique_candidates(
        candidates, profile_id
    )

    documents = {
        item.reference.source_id: item
        for item in candidates
        if item.reference.source_type
        == "knowledge_document"
    }

    chunks = {
        item.reference.source_id: item
        for item in candidates
        if item.reference.source_type
        == "knowledge_chunk"
        and item.parent_document_id in documents
    }

    authorized = []

    for item in candidates:

        source_type = item.reference.source_type

        if source_type == "knowledge_chunk":

            if item.parent_document_id not in documents:
                continue

        if source_type == "structured_memory":

            if item.parent_document_id:

                if item.parent_document_id not in documents:
                    continue

            if item.source_chunk_id:

                chunk = chunks.get(item.source_chunk_id)

                if chunk is None:
                    continue

                if (
                    chunk.parent_document_id
                    != item.parent_document_id
                ):
                    continue

        authorized.append(item)

    return tuple(authorized)


def load_initial_candidates(cursor, request):
    """Load the first supported discovery source types."""

    verify_discovery_profile(cursor, request)

    candidates = []

    candidates.extend(
        load_structured_memories(cursor, request)
    )

    candidates.extend(
        load_knowledge_entries(cursor, request)
    )

    written = tuple(
        load_written_journals(cursor, request)
    )

    voice = tuple(
        load_voice_journals(cursor, request)
    )

    candidates.extend(written)
    candidates.extend(voice)

    candidates.extend(
        load_documents_and_chunks(
            cursor, request, written, voice
        )
    )

    candidates.extend(
        load_archive_assets(cursor, request)
    )

    from recall_store import audience_mask
    mask = audience_mask(cursor, request.owner_id, request.profile_id,
                         getattr(request, "audience", None))
    if mask:
        candidates=[item for item in candidates if not mask.reject(
            item.reference.source_type,item.reference.source_id,item.parent_document_id)
            and not mask.rules.hit(item.title,item.text)]
    return enforce_source_authorization(
        candidates,
        request.profile_id,
    )
