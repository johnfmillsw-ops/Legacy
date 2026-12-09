"""Persistent memory organization for Legacy."""

import uuid
import hashlib

from psycopg.types.json import Jsonb


def initialize_memory_collections(cursor):

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS memory_collections (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL
                REFERENCES profiles(id)
                ON DELETE CASCADE,
            collection_type TEXT NOT NULL
                CHECK (
                    collection_type IN ('journal', 'archive')
                ),
            title TEXT NOT NULL,
            normalized_title TEXT NOT NULL,
            instruction TEXT NOT NULL,
            native_journal_id TEXT,
            created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (
                profile_id,
                collection_type,
                normalized_title
            )
        )
    """)

    # Older production databases may already have memory_collections without
    # the journal link. Keep this migration additive so existing rows/data stay
    # intact when the service starts after deployment.
    cursor.execute("""
        ALTER TABLE memory_collections
        ADD COLUMN IF NOT EXISTS native_journal_id TEXT
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS memory_collection_items (
            id TEXT PRIMARY KEY,
            collection_id TEXT NOT NULL
                REFERENCES memory_collections(id)
                ON DELETE CASCADE,
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            segment_index INTEGER NOT NULL,
            segment_count INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            relevance TEXT NOT NULL,
            explanation TEXT NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (
                collection_id,
                source_type,
                source_id,
                segment_index,
                content_hash
            )
        )
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS
            idx_memory_collection_items_collection
        ON memory_collection_items(collection_id)
    """)


def create_or_get_collection(
    cursor,
    profile_id,
    collection_type,
    title,
    instruction,
):

    if collection_type not in ("journal", "archive"):
        raise ValueError("Unsupported collection type.")

    title = title.strip()

    if not title:
        raise ValueError("Collection name is required.")

    normalized = " ".join(title.casefold().split())

    cursor.execute("""
        INSERT INTO memory_collections (
            id,
            profile_id,
            collection_type,
            title,
            normalized_title,
            instruction
        )
        VALUES (%s, %s, %s, %s, %s, %s)

        ON CONFLICT (
            profile_id,
            collection_type,
            normalized_title
        )

        DO UPDATE SET
            updated_utc = NOW()

        RETURNING id
    """, (
        str(uuid.uuid4()),
        profile_id,
        collection_type,
        title,
        normalized,
        instruction,
    ))

    return cursor.fetchone()["id"]




def ensure_native_journal(cursor, collection_id):

    from journal_db import DEFAULT_DESIGN

    cursor.execute("""
        SELECT id, profile_id, title, native_journal_id
        FROM memory_collections
        WHERE id = %s
          AND collection_type = 'journal'
        FOR UPDATE
    """, (collection_id,))

    collection = cursor.fetchone()

    if collection is None:
        raise ValueError("Journal collection not found.")

    if collection["native_journal_id"]:
        return collection["native_journal_id"]

    journal_id = uuid.uuid4().hex

    cursor.execute("""
        INSERT INTO journals (
            id,
            profile_id,
            title,
            subtitle,
            design,
                    ai_default_enabled
        )
        VALUES (%s, %s, %s, %s, %s, TRUE)
    """, (
        journal_id,
        collection["profile_id"],
        collection["title"],
        "",
        Jsonb(DEFAULT_DESIGN),
    ))

    cursor.execute("""
        UPDATE memory_collections
        SET native_journal_id = %s
        WHERE id = %s
    """, (
        journal_id,
        collection_id,
    ))

    return journal_id


def execute_organization(
    cursor,
    request,
    result,
    destination_names=None,
):

    from memory_sources import load_initial_candidates
    from memory_semantics import split_text

    if request.scope != result.scope:
        raise ValueError("Organization scope mismatch.")

    if request.original_instruction != result.instruction:
        raise ValueError("Organization instruction mismatch.")

    if not result.selected:
        return tuple()

    destination_names = destination_names or {}

    current_sources = {
        item.reference: item
        for item in load_initial_candidates(cursor, request)
    }

    # Resolve every destination before creating anything.

    destinations = []

    for destination in result.destinations:

        title = (
            destination.name
            or destination_names.get(destination.type)
        )

        if not title or not title.strip():
            raise ValueError(
                "A destination name is required."
            )

        destinations.append((
            destination.type,
            title.strip(),
        ))

    # Verify that selected source content still exists.

    for memory in result.selected:

        candidate = current_sources.get(memory.reference)

        if candidate is None:
            raise ValueError(
                "A selected source is no longer available."
            )

        segments = split_text(candidate.text, 8000)

        if (
            len(segments) != memory.segment_count
            or not 0 <= memory.segment_index < len(segments)
            or segments[memory.segment_index] != memory.text
        ):
            raise ValueError(
                "A selected memory has changed."
            )

    results = []

    for collection_type, title in destinations:

        collection_id = create_or_get_collection(
            cursor,
            request.profile_id,
            collection_type,
            title,
            result.instruction,
        )

        native_journal_id = None

        if collection_type == "journal":
            native_journal_id = ensure_native_journal(
                cursor, collection_id
            )

        added = 0

        for memory in result.selected:

            digest = hashlib.sha256(
                memory.text.encode("utf-8")
            ).hexdigest()

            cursor.execute("""
                INSERT INTO memory_collection_items (
                    id,
                    collection_id,
                    source_type,
                    source_id,
                    segment_index,
                    segment_count,
                    content_hash,
                    relevance,
                    explanation,
                    metadata
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s
                )
                ON CONFLICT (
                    collection_id,
                    source_type,
                    source_id,
                    segment_index,
                    content_hash
                )
                DO NOTHING
            """, (
                str(uuid.uuid4()),
                collection_id,
                memory.reference.source_type,
                memory.reference.source_id,
                memory.segment_index,
                memory.segment_count,
                digest,
                memory.relevance,
                memory.explanation,
                Jsonb({
                    "title": memory.title,
                    "event_date": memory.event_date,
                    "parent_document_id":
                        memory.parent_document_id,
                    "parent_journal_id":
                        memory.parent_journal_id,
                }),
            ))

            added += cursor.rowcount

        results.append({
            "collection_id": collection_id,
            "native_journal_id": native_journal_id,
            "type": collection_type,
            "title": title,
            "added": added,
            "matched": len(result.selected),
        })

    return tuple(results)


def list_memory_collections(cursor, request):

    from memory_sources import verify_discovery_profile

    verify_discovery_profile(cursor, request)

    cursor.execute("""
        SELECT
            c.id,
            c.collection_type,
            c.title,
            c.created_utc,
            c.updated_utc,
            COUNT(i.id) AS item_count
        FROM memory_collections c
        LEFT JOIN memory_collection_items i
            ON i.collection_id = c.id
        WHERE c.profile_id = %s
        GROUP BY c.id
        ORDER BY c.updated_utc DESC
    """, (request.profile_id,))

    return cursor.fetchall()
