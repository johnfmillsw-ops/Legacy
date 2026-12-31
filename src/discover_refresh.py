"""Independent Discover refresh; no model or Guidance writes."""

import logging
import threading
import time

from discover_storage import discover_connection

# A dedicated lock; manual and scheduled refreshes cannot overlap.
REFRESH_LOCK_ID = 684217904


def _eligible_profiles(due_only=False):
    with discover_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("""
                SELECT p.id, p.owner_id
                FROM profiles p
                WHERE p.profile_data->'consent'->'has_consent' = 'true'::jsonb
                  AND p.profile_data->'consent'->'allow_remote_processing' = 'true'::jsonb
                  AND NOT EXISTS (
                      SELECT 1 FROM discover_settings ds
                      WHERE ds.owner_id = p.owner_id
                        AND ds.personalization_enabled IS FALSE
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM profiles other
                      WHERE other.owner_id = p.owner_id AND other.id <> p.id
                  )
                  AND (NOT %s OR NOT EXISTS (
                      SELECT 1 FROM discover_feed_cache f
                      LEFT JOIN legacy30_recall r ON r.profile_id=p.id
                      LEFT JOIN discover_settings ds ON ds.owner_id=p.owner_id
                      WHERE f.owner_id = p.owner_id AND f.category_id IN ('videos', 'articles')
                        AND f.expires_utc > now()
                        AND f.generated_utc > GREATEST(
                            now() - interval '6 hours', r.changed_utc, ds.updated_utc,
                            (SELECT MAX(m.updated_utc) FROM structured_memories m
                             WHERE m.profile_id=p.id),
                            (SELECT MAX(e.updated_utc) FROM journal_entries e
                             JOIN journals j ON e.journal_id=j.id
                             WHERE j.profile_id=p.id AND e.document_id IS NOT NULL),
                            (SELECT pm.updated_utc FROM personality_models pm
                             WHERE pm.profile_id=p.id AND pm.status='ready'),
                            (SELECT MAX(b.completed_utc) FROM personality_baseline_assessments b
                             WHERE b.profile_id=p.id),
                            (SELECT MAX(g.completed_utc) FROM guidance_jobs g
                             WHERE g.profile_id=p.id AND g.owner_id=p.owner_id
                               AND g.friend_id IS NULL AND g.status='completed')
                        )
                      HAVING count(DISTINCT f.category_id)=2
                  ))
                ORDER BY p.id
            """, (due_only,))
            return cur.fetchall()


def _refresh_profiles(due_only=False):
    from discover_generation import generate_feeds
    from discover_feed_cache import store_feeds
    from discover_reader import remember_home_order

    started = time.perf_counter()
    profiles = _eligible_profiles(due_only)
    if not profiles:
        return 0
    completed = skipped = failed = 0

    for index, profile in enumerate(profiles, 1):
        try:
            # Generation is read-only. Only the Discover cache is written.
            result = generate_feeds(
                profile["id"], profile["owner_id"], persist=False,
            )
            status = result["status"]

            if status != "completed" or not any(result.get("feeds", {}).values()):
                skipped += 1
                print(f"[Discover] Profile {index}: skipped | {status}", flush=True)
                continue

            stored = store_feeds(
                profile["owner_id"], result["feeds"], profile_id=profile["id"],
                recall_revision=result["recall_revision"],
            )
            remember_home_order(profile["owner_id"], profile["id"],
                                result["recall_revision"], stored["expires_utc"],
                                result["home_order"])
            completed += 1
            sources = ", ".join(result["intelligence_sources"])
            print(f"[Discover] Profile {index}: completed | sources={sources}", flush=True)
            if result.get("local_impact"):
                print("[Discover] Top candidate positions changed | " + result["local_impact"],
                      flush=True)
        except Exception as exc:
            failed += 1
            print(
                f"[Discover] Profile {index}: failed | {type(exc).__name__}",
                flush=True,
            )

    print(
        f"[Discover] Profiles={len(profiles)} completed={completed} "
        f"skipped={skipped} failed={failed} "
        f"elapsed={time.perf_counter() - started:.2f}s",
        flush=True,
    )
    return failed


def refresh_all_profiles(*, due_only=False):
    # Session-scoped lock, released even on error/disconnect. Do not keep
    # a transaction open while the existing ranking functions run.
    with discover_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_try_advisory_lock(%s) AS acquired",
                (REFRESH_LOCK_ID,),
            )
            acquired = cur.fetchone()["acquired"]
        conn.commit()
        if not acquired:
            print("[Discover] Refresh already running.", flush=True)
            return 0
        try:
            return _refresh_profiles(due_only)
        finally:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (REFRESH_LOCK_ID,))
            conn.commit()


_wake = threading.Event()
_worker = None
_worker_lock = threading.Lock()


def request_refresh():
    """Wake an existing worker. Never generate on a request thread."""
    _wake.set()


def _refresh_loop():
    # Warm the full Home order once per startup. Later runs only do due work.
    # The existing PostgreSQL advisory lock also covers manual refreshes.
    _wake.wait(2)
    warm = True
    while True:
        _wake.clear()
        try:
            refresh_all_profiles(due_only=not warm)
            warm = False
        except Exception as exc:
            logging.getLogger(__name__).warning("Discover refresh unavailable: %s", type(exc).__name__)
        time.sleep(10)
        _wake.wait(110)


def start_discover_refresh():
    """Start one background refresh thread in the serving process."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_refresh_loop, name="legacy-discover", daemon=True)
            _worker.start()


if __name__ == "__main__":
    raise SystemExit(1 if refresh_all_profiles() else 0)
