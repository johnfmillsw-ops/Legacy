"""Consume existing Legacy intelligence for Discover."""

from discover_storage import discover_connection


MAX_GUIDANCE_RECORDS = 30
MAX_KNOWLEDGE_RECORDS = 100


def load_profile(profile_id, owner_id):

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT profile_data
                FROM profiles
                WHERE id = %s
                  AND owner_id = %s
                """,
                (profile_id, owner_id),
            )

            row = cur.fetchone()

            if row is None:
                raise PermissionError("Profile not found.")

            return row["profile_data"] or {}


def load_personality(profile_id, owner_id):

    from personality_view import build_personality_view

    return build_personality_view(
        profile_id,
        owner_id,
    )


def load_cognition(profile, profile_id, owner_id):

    from cognitive_model_context import (
        build_cognitive_model_context,
    )

    from cognitive_batch_scoring import (
        load_and_average_for_profile,
    )

    from cognitive_preferences import read_preferences

    context = build_cognitive_model_context(
        profile,
        profile_id,
        owner_id,
    )

    consent = profile.get("consent") or {}

    batch = None

    with discover_connection() as conn:
        with conn.cursor() as cur:
            preferences = read_preferences(
                cur,
                profile_id,
            )

    if (
        consent.get("has_consent") is True
        and preferences.get(
            "model_integration_enabled"
        ) is True
        and preferences.get("model_consent_utc")
        is not None
    ):
        batch = load_and_average_for_profile(
            profile_id,
            owner_id,
        )

    return {
        "cognitive_context": context,
        "experimental_batch_results": batch,
    }


def load_guidance(profile_id, owner_id):

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT
                    LEFT(j.question, 2000) AS question,
                    j.completed_utc
                FROM guidance_jobs j
                JOIN profiles p
                  ON p.id = j.profile_id
                WHERE j.profile_id = %s
                  AND j.owner_id = %s
                  AND p.owner_id = %s
                  AND j.friend_id IS NULL
                  AND j.status = 'completed'
                  AND j.answer IS NOT NULL
                ORDER BY j.completed_utc DESC NULLS LAST
                LIMIT %s
                """,
                (
                    profile_id,
                    owner_id,
                    owner_id,
                    MAX_GUIDANCE_RECORDS,
                ),
            )

            return [
                dict(row)
                for row in cur.fetchall()
            ]


def _history_sample(ordered_ids):
    """Keep a recent half plus an even sample back to the earliest eligible memory."""
    limit = MAX_KNOWLEDGE_RECORDS
    if len(ordered_ids) <= limit:
        return ordered_ids
    recent = limit // 2
    older = ordered_ids[recent:]
    slots = limit - recent
    return ordered_ids[:recent] + [
        older[i * (len(older) - 1) // (slots - 1)] for i in range(slots)
    ]


def load_knowledge(profile_id, owner_id, mask):
    """Collect up to 100 eligible sources. Never embed a withheld sibling."""
    from discover_feed_cache import verify_viewer
    from journal_privacy import resolve_ai_permission

    with discover_connection() as conn, conn.cursor() as cur:
        # Use one consistent snapshot for permission checks and text selection.
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        viewer = verify_viewer(cur, owner_id, profile_id, mask.rules.revision)
        cur.execute("""
            SELECT m.id, m.source_document_id, d.metadata->>'origin' AS origin,
                   e.id AS entry_id, e.journal_id, e.ai_preference, e.status,
                   e.allow_ai_processing, j.ai_default_enabled
            FROM structured_memories m
            JOIN profiles p ON p.id=m.profile_id AND p.owner_id=%s
            JOIN knowledge_documents d ON d.id=m.source_document_id AND d.profile_id=p.id
            JOIN knowledge_chunks c ON c.id=m.source_chunk_id AND c.document_id=d.id
            LEFT JOIN journal_entries e ON e.id=d.metadata->>'journal_entry_id'
                                       AND e.document_id=d.id
            LEFT JOIN journals j ON j.id=e.journal_id AND j.profile_id=p.id
            WHERE p.id=%s AND m.status='approved'
            ORDER BY m.created_utc DESC, m.id DESC
        """, (owner_id, profile_id))
        allowed = []
        consent = viewer["consent"]
        for row in cur:
            if mask.reject("memory", row["id"], row["source_document_id"]):
                continue
            if row["origin"] == "written_journal":
                if (not row["entry_id"] or row["ai_default_enabled"] is None
                        or mask.reject("entry", row["entry_id"])
                        or mask.reject("journal", row["journal_id"])
                        or row["allow_ai_processing"] is not True
                        or not resolve_ai_permission(row["ai_default_enabled"],
                                                     row["ai_preference"], row["status"], consent)):
                    continue
            allowed.append(row["id"])
        allowed = _history_sample(allowed)
        if not allowed:
            return []
        cur.execute("""
            SELECT m.category, LEFT(m.memory_text, 2000) AS memory_text, m.interpretation_type
            FROM legacy30_memories m
            JOIN profiles p ON p.id=m.profile_id
            WHERE p.owner_id=%s AND p.id=%s AND m.id=ANY(%s) AND m.status='approved'
            ORDER BY m.created_utc, m.id
        """, (owner_id, profile_id, allowed))
        return cur.fetchall()


def load_journal_vectors(profile_id, owner_id, mask):
    """One vote per indexed entry, including entries with zero extracted memories.

    Select eligible IDs before fetching vectors. Never read raw journal text
    here. A withheld memory also excludes its entire source document.
    """
    import numpy as np
    from discover_feed_cache import verify_viewer
    from journal_privacy import resolve_ai_permission
    from embeddings import MODEL_NAME, EMBEDDING_DIMENSIONS

    with discover_connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        viewer = verify_viewer(cur, owner_id, profile_id, mask.rules.revision)
        cur.execute("""
            SELECT e.id, e.journal_id, e.document_id, e.ai_preference, e.status,
                   j.ai_default_enabled
            FROM profiles p
            JOIN journals j ON j.profile_id=p.id
            JOIN journal_entries e ON e.journal_id=j.id
            JOIN knowledge_documents d ON d.id=e.document_id AND d.profile_id=p.id
            WHERE p.id=%s AND p.owner_id=%s AND e.status='published'
              AND e.allow_ai_processing IS TRUE
              AND d.metadata->>'origin'='written_journal'
              AND d.metadata->>'journal_entry_id'=e.id
              AND d.metadata->>'journal_id'=j.id
              AND d.metadata->'user_authorized'='true'::jsonb
              AND NOT EXISTS (
                  SELECT 1 FROM structured_memories m
                  LEFT JOIN knowledge_chunks mc ON mc.id=m.source_chunk_id
                  WHERE m.profile_id=p.id AND (m.source_document_id=d.id OR mc.document_id=d.id)
                    AND m.status IS DISTINCT FROM 'approved'
              )
            ORDER BY e.published_utc DESC NULLS LAST, e.created_utc DESC, e.id
        """, (profile_id, owner_id))
        documents = _history_sample([
            row["document_id"] for row in cur
            if not mask.reject("entry", row["id"], row["document_id"])
            and not mask.reject("journal", row["journal_id"])
            and resolve_ai_permission(row["ai_default_enabled"], row["ai_preference"],
                                      row["status"], viewer["consent"])
        ])
        if not documents:
            return []
        cur.execute("""
            SELECT d.id, part.embedding::text AS vector
            FROM knowledge_documents d
            JOIN profiles p ON p.id=d.profile_id
            JOIN LATERAL (
                SELECT c.embedding FROM knowledge_chunks c
                WHERE c.document_id=d.id AND c.embedding IS NOT NULL
                  AND c.embedding_model=%s
                ORDER BY c.chunk_index LIMIT 6
            ) part ON TRUE
            WHERE d.profile_id=%s AND p.owner_id=%s AND d.id=ANY(%s)
        """, (MODEL_NAME, profile_id, owner_id, documents))
        parts = {}
        for row in cur:
            vector = np.fromstring(row["vector"].strip("[]"), sep=",", dtype=np.float32)
            if (vector.shape == (EMBEDDING_DIMENSIONS,) and np.isfinite(vector).all()
                    and np.linalg.norm(vector) > 0):
                parts.setdefault(row["id"], []).append(vector)
    vectors = [np.mean(parts[key], axis=0) for key in documents if key in parts]
    return [v for v in vectors if np.linalg.norm(v) > 0]


def _general_traits(cur, profile_id, owner_id):
    """Use only scored trait definitions, never quotations or profile prose."""
    from personality_framework import FRAMEWORK_VERSION, TRAITS
    cur.execute("""
        SELECT t.trait_key, t.expression_score FROM personality_trait_profiles t
        JOIN profiles p ON p.id=t.profile_id
        JOIN personality_models pm ON pm.profile_id=t.profile_id
            AND pm.revision=t.model_revision AND pm.status='ready'
        WHERE p.id=%s AND p.owner_id=%s AND t.evidence_confidence > 0
          AND t.framework_version=%s AND t.expression_score BETWEEN 0 AND 100
        ORDER BY t.trait_key
    """, (profile_id, owner_id, FRAMEWORK_VERSION))
    traits = []
    for row in cur:
        definition = TRAITS.get(row["trait_key"])
        score = row["expression_score"]
        if definition and score != 50:
            anchor = "high_expression" if score > 50 else "low_expression"
            traits.append({"score": score, "interpretation": definition[anchor]})
    return {"groups": [{"traits": traits}]}


def build_discover_intelligence(profile_id, owner_id):
    from discover_feed_cache import verify_viewer
    from recall_store import current
    mask = current(owner_id, profile_id)
    revision = mask.rules.revision
    result = dict(personality=None, cognition=None, guidance=[], knowledge=[],
                  unavailable={}, recall_revision=revision)
    with discover_connection() as conn, conn.cursor() as cur:
        verify_viewer(cur, owner_id, profile_id, revision)
        if mask:
            # Old Guidance and narrative summaries can repeat withheld sources.
            # Keep general traits and independently authorized memories.
            result["personality"] = _general_traits(cur, profile_id, owner_id)
    if not mask:
        result["personality"] = load_personality(profile_id, owner_id)
        result["guidance"] = load_guidance(profile_id, owner_id)
    result["journal_vectors"] = load_journal_vectors(profile_id, owner_id, mask)
    result["knowledge"] = load_knowledge(profile_id, owner_id, mask)
    return result
