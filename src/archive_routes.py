from flask import Blueprint, jsonify, session
from flask_login import login_required, current_user

from database import database_connection

archive_bp = Blueprint(
    "archive_records",
    __name__,
    url_prefix="/api/archive",
)


def serialize(record):
    return {
        key: value.isoformat()
        if hasattr(value, "isoformat")
        else value
        for key, value in record.items()
    }


def active_profile_id():
    return session.get("profile_id")


@archive_bp.get("/collections")
@login_required
def collections():

    profile_id = active_profile_id()

    if not profile_id:
        return jsonify({"error": "No active profile."}), 403

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT id FROM profiles
                WHERE id = %s AND owner_id = %s
                """,
                (profile_id, current_user.id),
            )

            if cursor.fetchone() is None:
                return jsonify({"error": "Access denied."}), 403

            cursor.execute(
                """
                SELECT
                    d.id,
                    d.title,
                    d.source_type,
                    d.created_utc,
                    LEFT(d.original_text, 220) AS preview
                FROM legacy30_documents d
                JOIN profiles p ON p.id = d.profile_id
                WHERE d.profile_id = %s
                  AND p.owner_id = %s
                ORDER BY d.created_utc DESC
                """,
                (profile_id, current_user.id),
            )

            documents = [
                serialize(row)
                for row in cursor.fetchall()
            ]

            cursor.execute(
                """
                SELECT
                    m.id,
                    m.category,
                    m.status,
                    m.event_date,
                    m.created_utc,
                    m.source_document_id,
                    LEFT(m.memory_text, 220) AS preview
                FROM legacy30_memories m
                JOIN profiles p ON p.id = m.profile_id
                WHERE m.profile_id = %s
                  AND p.owner_id = %s
                  AND m.status <> 'rejected'
                ORDER BY m.created_utc DESC
                """,
                (profile_id, current_user.id),
            )

            memories = [
                serialize(row)
                for row in cursor.fetchall()
            ]

            cursor.execute("""
                SELECT
                    c.id,
                    c.title,
                    c.collection_type,
                    c.created_utc,
                    c.updated_utc,
                    COUNT(i.id) AS item_count
                FROM memory_collections c
                JOIN profiles p
                    ON p.id = c.profile_id
                LEFT JOIN memory_collection_items i
                    ON i.collection_id = c.id
                WHERE c.profile_id = %s
                  AND p.owner_id = %s
                  AND c.collection_type = 'archive'
                GROUP BY c.id
                ORDER BY c.updated_utc DESC
            """, (profile_id, current_user.id))

            organized_collections = [
                serialize(row)
                for row in cursor.fetchall()
            ]

    return jsonify({
        "documents": documents,
        "memories": memories,
        "organized_collections": organized_collections,
    })


@archive_bp.get("/documents/<document_id>")
@login_required
def document_detail(document_id):

    profile_id = active_profile_id()

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT
                    d.id,
                    d.title,
                    d.source_type,
                    d.original_text,
                    d.created_utc
                FROM legacy30_documents d
                JOIN profiles p ON p.id = d.profile_id
                WHERE d.id = %s
                  AND d.profile_id = %s
                  AND p.owner_id = %s
                """,
                (document_id, profile_id, current_user.id),
            )

            document = cursor.fetchone()

            if document is None:
                return jsonify({"error": "Document not found."}), 404

            cursor.execute(
                """
                SELECT
                    m.id,
                    m.category,
                    m.status,
                    m.event_date,
                    LEFT(m.memory_text, 220) AS preview
                FROM legacy30_memories m
                JOIN profiles p ON p.id = m.profile_id
                WHERE m.source_document_id = %s
                  AND m.profile_id = %s
                  AND p.owner_id = %s
                  AND m.status <> 'rejected'
                ORDER BY m.created_utc DESC
                """,
                (document_id, profile_id, current_user.id),
            )

            memories = [
                serialize(row)
                for row in cursor.fetchall()
            ]

    return jsonify({
        "document": serialize(document),
        "memories": memories,
    })


@archive_bp.get("/memories/<memory_id>")
@login_required
def memory_detail(memory_id):

    profile_id = active_profile_id()

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT
                    m.id,
                    m.category,
                    m.memory_text,
                    m.source_excerpt,
                    m.interpretation_type,
                    m.status,
                    m.event_date,
                    m.created_utc,
                    d.id AS document_id,
                    d.title AS document_title
                FROM legacy30_memories m
                JOIN profiles p ON p.id = m.profile_id
                LEFT JOIN legacy30_documents d
                    ON d.id = m.source_document_id
                   AND d.profile_id = m.profile_id
                WHERE m.id = %s
                  AND m.profile_id = %s
                  AND p.owner_id = %s
                  AND m.status <> 'rejected'
                """,
                (memory_id, profile_id, current_user.id),
            )

            memory = cursor.fetchone()

            if memory is None:
                return jsonify({"error": "Memory not found."}), 404

    return jsonify({
        "memory": serialize(memory),
    })


@archive_bp.get("/organized/<collection_id>")
@login_required
def organized_collection_detail(collection_id):

    import hashlib

    from memory_discovery import DiscoveryRequest
    from memory_sources import load_initial_candidates
    from recall_store import OWNER_CONTEXT
    from memory_semantics import split_text

    profile_id = active_profile_id()

    if not profile_id:
        return jsonify({"error": "No active profile."}), 403

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT c.*
                FROM memory_collections c
                JOIN profiles p ON p.id = c.profile_id
                WHERE c.id = %s
                  AND c.profile_id = %s
                  AND p.owner_id = %s
            """, (
                collection_id,
                profile_id,
                current_user.id,
            ))

            collection = cursor.fetchone()

            if collection is None:
                return jsonify({
                    "error": "Collection not found."
                }), 404

            request = DiscoveryRequest(
                audience=OWNER_CONTEXT,
                owner_id=current_user.id,
                profile_id=profile_id,
                original_instruction=collection["instruction"],
                scope="Collection contents",
            )

            try:
                candidates = load_initial_candidates(
                    cursor, request
                )
            except PermissionError:
                return jsonify({
                    "error": "Collection unavailable."
                }), 403

            sources = {
                (
                    item.reference.source_type,
                    item.reference.source_id,
                ): item
                for item in candidates
            }

            cursor.execute("""
                SELECT *
                FROM memory_collection_items
                WHERE collection_id = %s
                ORDER BY created_utc, segment_index
            """, (collection_id,))

            items = []
            unavailable = 0

            for row in cursor.fetchall():

                candidate = sources.get((
                    row["source_type"],
                    row["source_id"],
                ))

                if candidate is None:
                    unavailable += 1
                    continue

                segments = split_text(
                    candidate.text, 8000
                )

                index = row["segment_index"]

                if (
                    len(segments) != row["segment_count"]
                    or not 0 <= index < len(segments)
                ):
                    unavailable += 1
                    continue

                text = segments[index]

                digest = hashlib.sha256(
                    text.encode("utf-8")
                ).hexdigest()

                if digest != row["content_hash"]:
                    unavailable += 1
                    continue

                items.append({
                    "id": row["id"],
                    "title": candidate.title,
                    "text": text,
                    "source_type": row["source_type"],
                    "source_id": row["source_id"],
                    "event_date": candidate.event_date,
                    "recorded_date": candidate.recorded_date,
                    "relevance": row["relevance"],
                    "explanation": row["explanation"],
                })

    if collection["collection_type"] == "journal":
        from memory_original_content import resolve_original_content

        items = resolve_original_content(items, candidates)

    return jsonify({
        "success": True,
        "collection": serialize(collection),
        "items": items,
        "item_count": len(items),
        "unavailable_count": unavailable,
    })


@archive_bp.get("/organized")
@login_required
def organized_collections():

    profile_id = active_profile_id()

    if not profile_id:
        return jsonify({
            "error": "No active profile."
        }), 403

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    c.id,
                    c.title,
                    c.collection_type,
                    c.created_utc,
                    c.updated_utc,
                    COUNT(i.id) AS item_count
                FROM memory_collections c
                JOIN profiles p
                    ON p.id = c.profile_id
                LEFT JOIN memory_collection_items i
                    ON i.collection_id = c.id
                WHERE c.profile_id = %s
                  AND p.owner_id = %s
                GROUP BY c.id
                ORDER BY c.updated_utc DESC
            """, (
                profile_id,
                current_user.id,
            ))

            collections = [
                serialize(row)
                for row in cursor.fetchall()
            ]

    return jsonify({
        "journals": [
            item for item in collections
            if item["collection_type"] == "journal"
        ],
        "archives": [
            item for item in collections
            if item["collection_type"] == "archive"
        ],
    })


@archive_bp.get("/organized/journal/<journal_id>")
@login_required
def organized_native_journal(journal_id):

    profile_id = active_profile_id()

    if not profile_id:
        return jsonify({"error": "No active profile."}), 403

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT c.id
                FROM memory_collections c
                JOIN journals j
                    ON j.id = c.native_journal_id
                    AND j.profile_id = c.profile_id
                JOIN profiles p
                    ON p.id = c.profile_id
                WHERE j.id = %s
                  AND c.profile_id = %s
                  AND p.owner_id = %s
                  AND c.collection_type = 'journal'
            """, (
                journal_id,
                profile_id,
                current_user.id,
            ))

            collection = cursor.fetchone()

    if collection is None:
        return jsonify({
            "success": True,
            "items": [],
            "item_count": 0,
            "unavailable_count": 0,
        })

    return organized_collection_detail(collection["id"])
