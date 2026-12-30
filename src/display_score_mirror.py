"""Process-local, owner-scoped display snapshots; never updates model data."""

import logging
import threading
import time
from math import isfinite

from database import database_connection
from display_profile import consent_hint

log = logging.getLogger(__name__)
INTERVAL_SECONDS = 30
LOCK = threading.RLock()
STOP = threading.Event()
PUBLISHER = None
MIRRORS = {}

# Version metadata only. The same committed inputs used by the original
# getters are fingerprinted without transferring memory or journal text.
STATE_SQL = """
WITH p AS (
    SELECT id, owner_id,
           CASE WHEN (xmin::text || ':' || ctid::text) = %s::text
                THEN %s::jsonb ELSE profile_data -> 'consent' END AS consent
    FROM profiles
    __PROFILE_SCOPE__
), approved AS (
    SELECT m.id, m.profile_id, m.source_document_id, m.source_chunk_id,
           m.xmin::text AS ver
    FROM structured_memories m
    JOIN p ON p.id = m.profile_id
    WHERE m.status = 'approved'
      AND p.consent->'has_consent' = 'true'::jsonb
      AND p.consent->'allow_remote_processing' = 'true'::jsonb
), assessments AS MATERIALIZED (
    -- Resolve each approved memory's assessments once. Joining evidence
    -- by profile first can otherwise pair every memory with every row.
    SELECT a.id, a.profile_id, a.xmin::text AS ver
    FROM personality_memory_assessments a
    JOIN approved m ON m.id = a.memory_id AND m.profile_id = a.profile_id
), docs AS (
    SELECT DISTINCT m.profile_id, d.id, d.xmin::text AS ver,
           d.metadata->>'origin' AS origin,
           d.metadata->>'journal_entry_id' AS journal_entry_id
    FROM approved m
    JOIN knowledge_documents d
      ON d.id = m.source_document_id AND d.profile_id = m.profile_id
), trait_versions AS (
    SELECT p.id AS profile_id, 'baseline' AS source,
           b.id AS ident, b.xmin::text AS ver
    FROM personality_baseline_assessments b JOIN p ON p.id = b.profile_id
    WHERE b.status = 'completed'

    UNION ALL
    SELECT a.profile_id, 'evidence', e.id, e.xmin::text
    FROM personality_trait_evidence e
    JOIN assessments a
      ON a.id = e.assessment_id AND a.profile_id = e.profile_id

    UNION ALL
    SELECT a.profile_id, 'assessment', a.id, a.ver
    FROM assessments a

    UNION ALL
    SELECT m.profile_id, 'memory', m.id, m.ver FROM approved m

    UNION ALL
    SELECT d.profile_id, 'document', d.id, d.ver FROM docs d

    UNION ALL
    SELECT DISTINCT m.profile_id, 'chunk', c.id, c.xmin::text
    FROM approved m
    JOIN docs d ON d.id = m.source_document_id AND d.profile_id = m.profile_id
    JOIN knowledge_chunks c ON c.id = m.source_chunk_id AND c.document_id = d.id

    UNION ALL
    SELECT DISTINCT d.profile_id, 'journal_privacy', e.id,
           jsonb_build_array(
               e.journal_id, e.status, e.ai_preference,
               e.allow_ai_processing, e.document_id, j.ai_default_enabled
           )::text
    FROM docs d
    JOIN journal_entries e ON e.id = d.journal_entry_id
    JOIN journals j ON j.id = e.journal_id AND j.profile_id = d.profile_id
    WHERE d.origin = 'written_journal'

), iq_versions AS (
    SELECT p.id AS profile_id, 'assessment' AS source,
           a.id AS ident, a.xmin::text AS ver
    FROM cognitive_assessments a JOIN p ON p.id = a.profile_id
    WHERE a.instrument_id = 'legacy_cognitive_batch'
      AND a.status = 'completed' AND a.form_id IN ('form_a', 'form_b')

    UNION ALL
    SELECT p.id, 'result', r.assessment_id, r.xmin::text
    FROM cognitive_assessment_results r
    JOIN cognitive_assessments a
      ON a.id = r.assessment_id AND a.profile_id = r.profile_id
    JOIN p ON p.id = r.profile_id
    WHERE a.instrument_id = 'legacy_cognitive_batch'
      AND a.status = 'completed' AND a.form_id IN ('form_a', 'form_b')
      AND r.reporting_status = 'experimental_raw' AND r.scoring_version = 2

), trait_hashes AS (
    SELECT profile_id, md5(array_agg(
        ROW(source, ident, ver)::text ORDER BY source, ident, ver
    )::text) AS version
    FROM trait_versions GROUP BY profile_id

), iq_hashes AS (
    SELECT profile_id, md5(array_agg(
        ROW(source, ident, ver)::text ORDER BY source, ident, ver
    )::text) AS version
    FROM iq_versions GROUP BY profile_id
)
SELECT p.id, p.owner_id, p.consent,
       COALESCE(cp.display_on_home, FALSE) AS display_iq,
       COALESCE(t.version, md5('')) AS traits_version,
       COALESCE(i.version, md5('')) AS iq_version
FROM p
LEFT JOIN cognitive_preferences cp ON cp.profile_id = p.id
LEFT JOIN trait_hashes t ON t.profile_id = p.id
LEFT JOIN iq_hashes i ON i.profile_id = p.id
"""


def _read_states(profile_id=None, owner_id=None):
    if (profile_id is None) != (owner_id is None):
        raise ValueError("Both profile and owner are required for scoped reads.")
    if profile_id is None:
        scope, params = "", ()
    else:
        scope, params = "WHERE id = %s AND owner_id = %s", (profile_id, owner_id)

    sql = STATE_SQL.replace("__PROFILE_SCOPE__", scope)
    try:
        with database_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL statement_timeout = '2s'")
                cur.execute(sql, consent_hint(profile_id, owner_id) + params)
                return cur.fetchall()
    except Exception as error:
        log.warning("Display mirror state unavailable: %s", type(error).__name__)
        return None


def _version(state, kind):
    if not state or not isinstance(state.get("consent"), dict):
        return None
    consent = state["consent"]
    if consent.get("has_consent") is not True:
        return None
    if kind == "traits":
        return (
            state["traits_version"],
            consent.get("allow_remote_processing") is True,
        )
    if kind == "iq" and state.get("display_iq") is True:
        return (state["iq_version"],)
    return None


def _refresh_profile(before):
    # Import the original, unmodified getters only on the worker path.
    from home_identity_display import load_home_iq, load_home_traits

    profile_id = before["id"]
    owner_id = before["owner_id"]
    keys = {kind: (owner_id, profile_id, kind) for kind in ("traits", "iq")}
    work = {}
    for kind, key in keys.items():
        version = _version(before, kind)
        with LOCK:
            existing = MIRRORS.get(key)
            if version is None:
                MIRRORS.pop(key, None)
                continue
            if existing is not None and existing[0] == version:
                continue
        work[kind] = version

    if not work:
        return 0

    results = {}
    for kind, version in work.items():
        try:
            getter = load_home_traits if kind == "traits" else load_home_iq
            value = getter(profile_id, owner_id)
            if kind == "traits":
                if not isinstance(value, dict) or any(
                    number is not None and not isfinite(number)
                    for number in value.values()
                ):
                    raise ValueError("Invalid trait display output.")
                value = dict(value)
            elif value is not None and not isfinite(value):
                raise ValueError("Invalid cognitive display output.")
            results[kind] = (version, value)
        except Exception as error:
            log.warning("Display score refresh unavailable: %s", type(error).__name__)

    if not results:
        return 0

    # A concurrent edit or consent change must not publish an older result.
    states = _read_states(profile_id, owner_id)
    if not states or len(states) != 1:
        return 0
    after = states[0]
    published = 0
    with LOCK:
        for kind, (version, value) in results.items():
            if version == _version(after, kind):
                MIRRORS[keys[kind]] = (version, value)
                published += 1
    return published


def refresh_cycle():
    """Recalculate only missing or changed authorized display snapshots."""
    started = time.monotonic()
    states = _read_states()
    if states is None:
        return 0

    valid_accounts = {(row["owner_id"], row["id"]) for row in states}
    with LOCK:
        for key in list(MIRRORS):
            if key[:2] not in valid_accounts:
                MIRRORS.pop(key, None)

    refreshed = 0
    for state in states:
        if STOP.is_set():
            break
        refreshed += _refresh_profile(state)
        if STOP.wait(0.25):
            break

    if refreshed:
        print(
            f"[DisplayMirror] Published {refreshed} changed results "
            f"in {time.monotonic() - started:.2f}s.",
            flush=True,
        )
    return refreshed


def _publisher_loop():
    print("[DisplayMirror] 30-second display worker started.", flush=True)
    if STOP.wait(2):
        return
    while not STOP.is_set():
        started = time.monotonic()
        try:
            refresh_cycle()
        except Exception as error:
            log.warning("Display publisher unavailable: %s", type(error).__name__)
        # No overlapping cycles; unchanged profiles are never recalculated.
        elapsed = time.monotonic() - started
        if STOP.wait(max(1.0, INTERVAL_SECONDS - elapsed)):
            return


def start_display_score_publisher():
    global PUBLISHER
    with LOCK:
        if PUBLISHER is not None and PUBLISHER.is_alive():
            return
        STOP.clear()
        PUBLISHER = threading.Thread(
            target=_publisher_loop,
            name="legacy-display-publisher",
            daemon=True,
        )
        PUBLISHER.start()


def read_home_mirror(profile_id, owner_id):
    """Read the cache after verifying current ownership and inputs."""
    display = {"iq": None, "traits": {}}
    keys = {kind: (owner_id, profile_id, kind) for kind in ("traits", "iq")}

    with LOCK:
        cached = {kind: MIRRORS.get(key) for kind, key in keys.items()}
    if not any(entry is not None for entry in cached.values()):
        return display

    # Fail closed on a changed version, missing consent or database error.
    # This path never invokes calculation and never queues model work.
    states = _read_states(profile_id, owner_id)
    if not states or len(states) != 1:
        return display
    state = states[0]

    for kind, entry in cached.items():
        if entry is None:
            continue
        version, value = entry
        if version != _version(state, kind):
            continue
        display[kind] = dict(value) if kind == "traits" else value
    return display
