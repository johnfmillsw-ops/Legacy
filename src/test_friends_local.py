from pathlib import Path
from uuid import uuid4
from time import perf_counter
import os

from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

config = conninfo_to_dict(os.environ["DATABASE_URL"])

if (
    config.get("host") != "127.0.0.1"
    or config.get("dbname") != "legacy_intelligence"
    or config.get("port", "5432") != "5432"
    or config.get("hostaddr")
    or config.get("service")
):
    raise SystemExit("STOP: Unexpected database configuration.")

from database import database_connection
from friends_db import (
    send_friend_request,
    update_friendship,
    list_friendships,
)

run_id = uuid4().hex

a, b, c = [uuid4().hex for _ in range(3)]

email_a = f"friends-a-{run_id}@example.invalid"
email_b = f"friends-b-{run_id}@example.invalid"
email_c = f"friends-c-{run_id}@example.invalid"

passed = 0


def check(name, condition):
    global passed

    if not condition:
        raise AssertionError(f"FAIL: {name}")

    passed += 1
    print(f"PASS: {name}")


with database_connection() as conn:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT current_database() AS db,
                   host(inet_server_addr()) AS host,
                   inet_server_port() AS port
        """)

        server = cur.fetchone()

        if (
            server["db"] != "legacy_intelligence"
            or server["host"] != "127.0.0.1"
            or server["port"] != 5432
        ):
            raise SystemExit("STOP: Unexpected database server.")

print("=== FRIENDS FUNCTIONAL TESTS ===")

try:
    with database_connection() as conn:
        with conn.cursor() as cur:
            for user_id, email, name in [
                (a, email_a, "Test Friend A"),
                (b, email_b, "Test Friend B"),
                (c, email_c, "Test Friend C"),
            ]:
                cur.execute("""
                    INSERT INTO users (
                        id, email, password_hash
                    )
                    VALUES (%s, %s, %s)
                """, (user_id, email, "disabled-test-account"))

                cur.execute("""
                    INSERT INTO profiles (
                        id, owner_id, display_name
                    )
                    VALUES (%s, %s, %s)
                """, (uuid4().hex, user_id, name))

    check("Temporary accounts created", True)

    result = send_friend_request(a, email_a)
    check("Self-request prevented", not result["success"])

    result = send_friend_request(
        a, f"missing-{run_id}@example.invalid"
    )
    check("Unknown account handled", not result["success"])

    result = send_friend_request(a, email_b)
    check("Friend request sent", result["success"])

    friendship_id = result["friendship"]["id"]

    result = send_friend_request(a, email_b)
    check("Duplicate request prevented", not result["success"])

    result = send_friend_request(b, email_a)
    check("Reverse duplicate prevented", not result["success"])

    outgoing = list_friendships(a, "outgoing")
    check("Outgoing request visible", len(outgoing["items"]) == 1)

    incoming = list_friendships(b, "incoming")
    check("Incoming request visible", len(incoming["items"]) == 1)

    result = update_friendship(c, friendship_id, "accept")
    check("Unrelated account cannot accept", not result["success"])

    result = update_friendship(a, friendship_id, "accept")
    check("Sender cannot accept own request", not result["success"])

    result = update_friendship(b, friendship_id, "accept")
    check("Recipient accepts request", result["success"])

    friends_a = list_friendships(a)
    friends_b = list_friendships(b)

    check("Friend visible to sender", len(friends_a["items"]) == 1)
    check("Friend visible to recipient", len(friends_b["items"]) == 1)

    check(
        "Correct friend display name",
        friends_a["items"][0]["display_name"] == "Test Friend B"
    )

    check(
        "Accepted request leaves pending list",
        len(list_friendships(b, "incoming")["items"]) == 0
    )

    check(
        "Unrelated account sees no friends",
        len(list_friendships(c)["items"]) == 0
    )

    result = send_friend_request(a, email_c)
    check("Second friend request sent", result["success"])

    second_id = result["friendship"]["id"]

    result = update_friendship(c, second_id, "accept")
    check("Second friendship accepted", result["success"])

    page = list_friendships(a, limit=1)

    check(
        "Pagination works",
        len(page["items"]) == 1 and page["has_more"]
    )

    page_two = list_friendships(a, limit=1, offset=1)

    check(
        "Second page returns different friend",
        len(page_two["items"]) == 1
        and page_two["items"][0]["friendship_id"]
        != page["items"][0]["friendship_id"]
        and not page_two["has_more"]
    )

    print("\n=== INITIAL PERFORMANCE SAMPLE ===")

    timings = []

    for _ in range(20):
        start = perf_counter()
        list_friendships(a)
        timings.append((perf_counter() - start) * 1000)

    timings.sort()

    median = (timings[9] + timings[10]) / 2

    print(f"Median friends lookup: {median:.2f} ms")
    print(f"Slowest lookup: {max(timings):.2f} ms")

    print("\n=== REMAINING FUNCTIONAL TESTS ===")

    result = update_friendship(c, friendship_id, "remove")
    check("Unrelated account cannot remove", not result["success"])

    result = update_friendship(a, friendship_id, "remove")
    check("Friend removed", result["success"])

    check(
        "Removal reflected on both accounts",
        len(list_friendships(a)["items"]) == 1
        and len(list_friendships(b)["items"]) == 0
    )

    result = send_friend_request(a, email_b)
    check("Friend can be requested again", result["success"])

    friendship_id = result["friendship"]["id"]

    result = update_friendship(b, friendship_id, "decline")
    check("Request declined", result["success"])

    result = send_friend_request(a, email_b)
    check("Request can be renewed", result["success"])

    friendship_id = result["friendship"]["id"]

    result = update_friendship(a, friendship_id, "cancel")
    check("Outgoing request cancelled", result["success"])

    check(
        "Cancelled request no longer pending",
        len(list_friendships(a, "outgoing")["items"]) == 0
        and len(list_friendships(b, "incoming")["items"]) == 0
    )

    print(f"\n=== ALL {passed} CHECKS PASSED ===")

finally:
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                DELETE FROM users
                WHERE id IN (%s, %s, %s)
            """, (a, b, c))

            cur.execute("""
                SELECT COUNT(*) AS remaining
                FROM friendships
                WHERE requester_id IN (%s, %s, %s)
                   OR recipient_id IN (%s, %s, %s)
            """, (a, b, c, a, b, c))

            remaining = cur.fetchone()["remaining"]

            print("\n=== CLEANUP ===")
            print("Temporary accounts deleted.")
            print("Remaining test friendships:", remaining)
