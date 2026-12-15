import time

from discover_storage import discover_connection
from discover_generation import generate_feeds


def refresh_all_profiles():

    started = time.perf_counter()

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("SET TRANSACTION READ ONLY")

            cur.execute("""
                SELECT id, owner_id
                FROM profiles
                ORDER BY id
            """)

            profiles = cur.fetchall()

    completed = 0
    skipped = 0
    failed = 0

    for index, profile in enumerate(profiles, 1):

        try:

            result = generate_feeds(
                profile["id"],
                profile["owner_id"],
                persist=True,
            )

            status = result["status"]

            if status == "completed":

                completed += 1

                print(
                    f"Profile {index}: completed | "
                    f"{result['feed_counts']}",
                    flush=True,
                )

            else:

                skipped += 1

                print(
                    f"Profile {index}: skipped | {status}",
                    flush=True,
                )

        except Exception as exc:

            failed += 1

            print(
                f"Profile {index}: failed | "
                f"{type(exc).__name__}",
                flush=True,
            )

    print("Profiles:", len(profiles))
    print("Completed:", completed)
    print("Skipped:", skipped)
    print("Failed:", failed)
    print("Elapsed seconds:", round(
        time.perf_counter() - started, 2
    ))

    return failed


if __name__ == "__main__":
    raise SystemExit(
        1 if refresh_all_profiles() else 0
    )
