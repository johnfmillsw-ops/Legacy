"""Local-only manual grants and rollback-only accounting verification."""

import argparse
from pathlib import Path
import uuid

import psycopg

from voice_profiles_local import verified_local_connection
from voice_profiles import enroll_existing_voice, reserve_voice_usage, voice_profile_status
from voice_credits import (
    ListenerCreditsExceeded, grant_listener_credits,
    listener_credit_balance, reserve_listener_credits,
)

HERE = Path(__file__).resolve().parent


def migrate():
    with verified_local_connection() as conn:
        conn.execute((HERE / "voice_credits_migration.sql").read_text())
        found = conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'voice_listener_credits'
        """).fetchall()
        if {r["column_name"] for r in found} != {
            "user_id", "month_utc", "allocated_characters",
            "reserved_characters", "generation_requests",
        }:
            raise RuntimeError("Unexpected listener schema.")
    print("Local listener credit table installed. Existing tables unchanged.")


def find_user(conn, display_name):
    rows = conn.execute("""
        SELECT owner_id, display_name FROM profiles
        WHERE lower(display_name) = lower(%s)
        LIMIT 2
    """, (display_name.strip(),)).fetchall()
    if len(rows) != 1:
        raise ValueError("Display name must identify exactly one local profile.")
    return rows[0]


def verify():
    passed = 0

    def check(label, condition):
        nonlocal passed
        if not condition:
            raise AssertionError("FAIL: " + label)
        passed += 1
        print("PASS:", label)

    def rejected(label, action):
        try:
            action()
        except ListenerCreditsExceeded:
            check(label, True)
        else:
            check(label, False)

    with verified_local_connection() as conn:
        owner, listener, other, profile = [uuid.uuid4().hex for _ in range(4)]
        for account in (owner, listener, other):
            conn.execute("""
                INSERT INTO users (id, email, password_hash)
                VALUES (%s, %s, 'disabled-voice-listener-fixture')
            """, (account, account + "@example.invalid"))
        conn.execute("""
            INSERT INTO profiles (id, owner_id, display_name)
            VALUES (%s, %s, 'Voice credits test')
        """, (profile, owner))
        enroll_existing_voice(conn, owner, profile, "fake_" + uuid.uuid4().hex, 100)
        check("Unallocated listener has zero credits", listener_credit_balance(conn, listener) == 0)
        rejected("Unallocated listener cannot generate", lambda: reserve_listener_credits(conn, listener, 1))
        grant_listener_credits(conn, listener, 10)
        check("Credits belong to the visitor, not the owner",
              listener_credit_balance(conn, listener) == 10
              and listener_credit_balance(conn, owner) == 0)
        grant_listener_credits(conn, other, 20)
        # Both allocations must change atomically; nested transaction is a
        # savepoint so the fixture records remain entirely uncommitted.
        try:
            with conn.transaction():
                reserve_voice_usage(conn, owner, profile, "x" * 11)
                reserve_listener_credits(conn, listener, 11)
        except ListenerCreditsExceeded:
            check("Insufficient listener credits reject the entire reservation", True)
        else:
            check("Insufficient listener credits reject the entire reservation", False)
        check("No partial owner-cap charge on listener denial",
              voice_profile_status(conn, owner, profile)["reserved_characters"] == 0)
        with conn.transaction():
            reserve_voice_usage(conn, owner, profile, "abcd")
            remaining = reserve_listener_credits(conn, listener, 4)
        check("Generation spends visitor credits and measures owner cap",
              remaining == 6
              and voice_profile_status(conn, owner, profile)["reserved_characters"] == 4)
        check("Unrelated account balance untouched", listener_credit_balance(conn, other) == 20)
        grant_listener_credits(conn, listener, 10)
        check("Repeating a grant does not reset spent credits", listener_credit_balance(conn, listener) == 6)
        try:
            grant_listener_credits(conn, listener, 3)
        except ValueError:
            check("Cannot shrink allocation below already spent credits", True)
        else:
            check("Cannot shrink allocation below already spent credits", False)
        reserve_listener_credits(conn, listener, 6)
        rejected("No usage beyond listener allocation", lambda: reserve_listener_credits(conn, listener, 1))
        conn.execute("""
            INSERT INTO voice_listener_credits
            (user_id, month_utc, allocated_characters)
            VALUES (%s, (date_trunc('month', NOW() AT TIME ZONE 'UTC')
                         - interval '1 month')::date, 100)
        """, (listener,))
        check("Prior grants remain available", listener_credit_balance(conn, listener) == 100)
        grant_listener_credits(conn, listener, 15)
        check("One request can use both grants", reserve_listener_credits(conn, listener, 103) == 2)
        check("No duplicate grant on refresh", listener_credit_balance(conn, listener) == 2)
        rejected("No overspend across grants", lambda: reserve_listener_credits(conn, listener, 3))
        conn.execute("DELETE FROM users WHERE id = %s", (listener,))
        check("Account deletion cascades listener credits",
              conn.execute("SELECT 1 FROM voice_listener_credits WHERE user_id=%s",
                           (listener,)).fetchone() is None)
        conn.rollback()
    print(f"Listener verification: {passed} checks passed. Fixtures rolled back.")
    print("No provider requests or existing account data changes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--migrate-local", action="store_true")
    group.add_argument("--verify-local", action="store_true")
    group.add_argument("--grant-listener", metavar="DISPLAY_NAME")
    group.add_argument("--status", metavar="DISPLAY_NAME")
    parser.add_argument("--monthly-characters", type=int)
    args = parser.parse_args()
    if args.migrate_local:
        migrate()
    elif args.verify_local:
        verify()
    else:
        name = args.grant_listener or args.status
        if args.grant_listener and args.monthly_characters is None:
            parser.error("--grant-listener requires --monthly-characters.")
        with verified_local_connection() as conn:
            row = find_user(conn, name)
            if args.grant_listener:
                grant_listener_credits(conn, row["owner_id"], args.monthly_characters)
            remaining = listener_credit_balance(conn, row["owner_id"])
        print(f'{row["display_name"]}: {remaining} listener voice credits remaining.')


if __name__ == "__main__":
    try:
        main()
    except (ValueError, psycopg.Error) as exc:
        if isinstance(exc, ValueError):
            raise SystemExit("STOP: " + str(exc)) from None
        raise SystemExit("STOP: Local database operation failed.") from None
