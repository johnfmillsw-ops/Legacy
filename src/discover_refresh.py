"""Independent Discover refresh; no model or Guidance writes."""

import time

from discover_storage import discover_connection

# A dedicated lock; manual and scheduled refreshes cannot overlap.
REFRESH_LOCK_ID = 684217904


def _eligible_profiles():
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
                ORDER BY p.id
            """)
            return cur.fetchall()


def _refresh_profiles():
    from discover_generation import generate_feeds
    from discover_feed_cache import store_feeds

    started = time.perf_counter()
    profiles = _eligible_profiles()
    completed = skipped = failed = 0

    for index, profile in enumerate(profiles, 1):
        try:
            # Use exactly the existing ranking and embeddings. Generation
            # itself is read-only; only the Discover cache is written.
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
            )
            completed += 1
            print(
                f"[Discover] Profile {index}: completed | {stored['stored']} items",
                flush=True,
            )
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


def refresh_all_profiles():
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
            return _refresh_profiles()
        finally:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (REFRESH_LOCK_ID,))
            conn.commit()


if __name__ == "__main__":
    raise SystemExit(1 if refresh_all_profiles() else 0)
