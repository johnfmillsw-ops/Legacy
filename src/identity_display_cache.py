"""Owner-scoped, versioned cache of Identity's existing display result.

This module performs no model writes, scoring, scheduling, or remote AI
requests. All cache misses delegate to the unchanged personality view.
"""
from collections import OrderedDict
from copy import deepcopy
import logging
from threading import Lock, RLock
from time import perf_counter
from weakref import WeakValueDictionary

from database import database_connection
from display_profile import consent_hint
from page_performance import page_timing, timed_call
from personality_view import build_personality_view

_LOG = logging.getLogger(__name__)
_MAX_PROFILES = 32
_CACHE = OrderedDict()
_CACHE_LOCK = RLock()
_PROFILE_LOCKS = WeakValueDictionary()

# The original view reads approved memories, source documents/chunks,
# journal authorization, baseline assessments, memory assessments, trait
# evidence, the model, and both kinds of portrait snapshots. Fingerprint
# all these dependencies in one statement, without fetching their text.
# PostgreSQL row versions detect committed inserts, edits, and deletions.
# Deliberately include even obsolete assessments/evidence: the original
# view checks assessment counts and source validity, not just model revision.
_VERSION_SQL = """
WITH p AS (
    SELECT id, owner_id,
           CASE WHEN (xmin::text || ':' || ctid::text) = %s::text
                THEN %s::jsonb ELSE profile_data -> 'consent' END AS consent
    FROM profiles
    WHERE id = %s AND owner_id = %s
), approved AS (
    SELECT m.id, m.profile_id, m.source_document_id, m.source_chunk_id,
           m.xmin::text || ':' || m.ctid::text AS ver
    FROM structured_memories m
    JOIN p ON p.id = m.profile_id
    WHERE m.status = 'approved'
), docs AS (
    SELECT DISTINCT d.id, d.profile_id,
           d.metadata ->> 'origin' AS origin,
           d.metadata ->> 'journal_entry_id' AS journal_entry_id,
           d.xmin::text || ':' || d.ctid::text AS ver
    FROM knowledge_documents d
    JOIN approved m ON m.source_document_id = d.id
                   AND m.profile_id = d.profile_id
), chunks AS (
    SELECT DISTINCT c.id, c.xmin::text || ':' || c.ctid::text AS ver
    FROM knowledge_chunks c
    JOIN approved m ON m.source_chunk_id = c.id
    JOIN docs d ON d.id = c.document_id
               AND d.id = m.source_document_id
               AND d.profile_id = m.profile_id
), journal_state AS (
    SELECT DISTINCT e.id, e.journal_id,
           jsonb_build_array(
               e.journal_id, e.status, e.ai_preference,
               e.allow_ai_processing, e.document_id,
               j.ai_default_enabled,
               e.xmin::text, e.ctid::text, j.xmin::text, j.ctid::text
           )::text AS ver
    FROM docs d
    JOIN journal_entries e ON e.id = d.journal_entry_id
    JOIN journals j ON j.id = e.journal_id AND j.profile_id = d.profile_id
    WHERE d.origin = 'written_journal'
), versions(kind, ident, ver) AS (
    SELECT 'memory', id, ver FROM approved
    UNION ALL SELECT 'document', id, ver FROM docs
    UNION ALL SELECT 'chunk', id, ver FROM chunks
    UNION ALL SELECT 'journal_privacy', id, ver FROM journal_state

    -- A contextual memory also depends on the sealed dialogue, even if
    -- the document and the journal entry themselves have not changed.
    UNION ALL
    SELECT DISTINCT 'guide', g.journal_id, g.xmin::text || ':' || g.ctid::text
    FROM journal_philosophy_guides g
    JOIN journal_state j ON j.journal_id = g.journal_id

    UNION ALL
    SELECT 'conversation', c.entry_id, c.xmin::text || ':' || c.ctid::text
    FROM journal_philosophy_conversations c
    JOIN journal_state j ON j.id = c.entry_id

    UNION ALL
    SELECT 'turn', t.entry_id, t.xmin::text || ':' || t.ctid::text
    FROM journal_philosophy_turns t
    JOIN journal_state j ON j.id = t.entry_id

    UNION ALL
    SELECT 'baseline', b.id, b.xmin::text || ':' || b.ctid::text
    FROM personality_baseline_assessments b JOIN p ON p.id = b.profile_id
    WHERE b.status = 'completed'

    UNION ALL
    SELECT 'assessment', a.id, a.xmin::text || ':' || a.ctid::text
    FROM personality_memory_assessments a JOIN p ON p.id = a.profile_id

    UNION ALL
    SELECT 'evidence', e.id, e.xmin::text || ':' || e.ctid::text
    FROM personality_trait_evidence e JOIN p ON p.id = e.profile_id

    UNION ALL
    SELECT 'model', m.profile_id,
           jsonb_build_array(m.status, m.revision, m.xmin::text, m.ctid::text)::text
    FROM personality_models m JOIN p ON p.id = m.profile_id

    UNION ALL
    SELECT 'trait_snapshot', t.trait_key, t.xmin::text || ':' || t.ctid::text
    FROM personality_trait_profiles t JOIN p ON p.id = t.profile_id

    UNION ALL
    SELECT 'formulation', f.formulation_key, f.xmin::text || ':' || f.ctid::text
    FROM personality_formulations f JOIN p ON p.id = f.profile_id
), signature AS (
    SELECT COALESCE(
        array_agg(ROW(kind, ident, ver)::text ORDER BY kind, ident, ver)::text,
        '{}'
    ) AS inputs FROM versions
)
SELECT COALESCE(p.consent -> 'has_consent' = 'true'::jsonb, FALSE) AS cache_allowed,
       encode(sha256(convert_to(
           -- A saved Guidance reply also updates profiles. The view uses
           -- only ownership and consent from that row. Its row version
           -- above still guards reuse of the request's consent hint.
           jsonb_build_array(p.id, p.owner_id, p.consent, signature.inputs)::text,
           'UTF8'
       )), 'hex') AS version
FROM p CROSS JOIN signature
"""


def _read_version(profile_id, owner_id):
    """Return a fingerprint only for a currently owned, consenting profile."""
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '2s'")
                hint = consent_hint(profile_id, owner_id)
                cursor.execute(_VERSION_SQL, hint + (profile_id, owner_id))
                row = cursor.fetchone()
        if row is None or row["cache_allowed"] is not True:
            return None
        return row["version"]
    except Exception as error:
        # A failed version check is never permission to serve older results.
        _LOG.warning("Identity display version unavailable: %s", type(error).__name__)
        return None


def _profile_lock(key):
    # Keep only locks that an active request still references.
    with _CACHE_LOCK:
        lock = _PROFILE_LOCKS.get(key)
        if lock is None:
            lock = Lock()
            _PROFILE_LOCKS[key] = lock
        return lock


def _cached(key, version):
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item is None:
            return None
        if version is None or item[0] != version:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        saved = item[1]
    return deepcopy(saved)


def _publish(key, version, result):
    # Store the complete Python result, preserving Decimal, dates and
    # other original types. Never share mutable cached objects with callers.
    snapshot = deepcopy(result)
    with _CACHE_LOCK:
        _CACHE[key] = (version, snapshot)
        _CACHE.move_to_end(key)
        while len(_CACHE) > _MAX_PROFILES:
            _CACHE.popitem(last=False)


def read_identity_display(profile_id, owner_id):
    """Reuse unchanged results; otherwise call the existing view verbatim."""
    key = (owner_id, profile_id)
    with _profile_lock(key):
        with page_timing("identity_check"):
            before = timed_call("identity_check", _read_version, profile_id, owner_id)
        saved = _cached(key, before)
        if saved is not None:
            return saved

        with page_timing("identity_build"):
            result = timed_call("identity_build", build_personality_view, profile_id, owner_id)
        if before is None:
            # No confirmed consent/version, or DB check failed: preserve
            # the original view's authorization and error behavior.
            return result

        with page_timing("identity_recheck"):
            after = timed_call("identity_recheck", _read_version, profile_id, owner_id)
        if after == before:
            _publish(key, before, result)
            return result

        # Inputs or access changed during calculation. Never publish that
        # snapshot. Use a fresh original view instead of an older cache.
        with page_timing("identity_rebuild"):
            return timed_call("identity_rebuild", build_personality_view, profile_id, owner_id)


def _verify():
    """Opt-in local parity/timing check, without starting app workers."""
    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SELECT id, owner_id FROM profiles ORDER BY id")
            profiles = cursor.fetchall()

    failures = 0
    verified = 0
    skipped = 0
    for number, row in enumerate(profiles, 1):
        profile_id, owner_id = row["id"], row["owner_id"]
        before = _read_version(profile_id, owner_id)
        if before is None:
            print(f"Profile {number}: cache unavailable or no consent; skipped.")
            skipped += 1
            continue
        key = (owner_id, profile_id)
        with _CACHE_LOCK:
            _CACHE.pop(key, None)

        started = perf_counter()
        original = build_personality_view(profile_id, owner_id)
        original_ms = (perf_counter() - started) * 1000

        first = read_identity_display(profile_id, owner_id)
        started = perf_counter()
        repeated = read_identity_display(profile_id, owner_id)
        repeated_ms = (perf_counter() - started) * 1000
        after = _read_version(profile_id, owner_id)

        with _CACHE_LOCK:
            stored = _CACHE.get(key)
            cached = stored is not None and stored[0] == after
        if before != after:
            print(f"Profile {number}: inputs changed during verification; retry.")
            failures += 1
        elif not cached or original != first or original != repeated:
            print(f"Profile {number}: parity verification FAILED.")
            failures += 1
        else:
            verified += 1
            print(f"Profile {number}: exact output match; "
                  f"original={original_ms:.1f}ms cached={repeated_ms:.1f}ms")
    print(f"Verification summary: {verified} matched, {skipped} skipped, {failures} failed.")
    return int(failures != 0 or verified == 0)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Verify Identity display parity.")
    parser.add_argument("--verify", action="store_true", required=True)
    parser.parse_args()
    raise SystemExit(_verify())
