"""Explicit local-only migration and rollback-only integration tests."""
import argparse
import ast
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
from uuid import uuid4

from dotenv import load_dotenv
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
LOCAL_DB = "legacy_intelligence"


@contextmanager
def verified_local_connection():
    load_dotenv()
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        raise SystemExit("STOP: DATABASE_URL is not configured.")
    try:
        config = conninfo_to_dict(dsn)
    except psycopg.Error:
        raise SystemExit("STOP: Invalid database configuration.") from None
    if (
        config.get("host") != "127.0.0.1"
        or config.get("dbname") != LOCAL_DB
        or config.get("port", "5432") != "5432"
        or config.get("hostaddr")
        or config.get("service")
        or os.environ.get("PGHOSTADDR")
        or os.environ.get("PGSERVICE")
        or os.environ.get("PGOPTIONS")
        or config.get("options")
    ):
        raise SystemExit(
            "STOP: Only the previously verified local 127.0.0.1:5432 "
            "legacy_intelligence database is allowed. No changes made."
        )
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as conn:
        result = conn.execute("""
            SELECT current_database() AS db,
                   host(inet_server_addr()) AS host,
                   inet_server_port() AS port
        """).fetchone()
        if (result["db"], result["host"], result["port"]) != (LOCAL_DB, "127.0.0.1", 5432):
            raise SystemExit("STOP: Database server identity did not match.")
        conn.execute("SET LOCAL search_path TO public, pg_catalog")
        yield conn


def migrate():
    with verified_local_connection() as conn:
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        conn.execute((HERE / "private_messages_migration.sql").read_text())
        expected = {
            "message_conversations": {
                "id", "user_low", "user_high", "created_utc",
                "last_message_utc", "last_seq",
            },
            "message_participants": {"conversation_id", "user_id", "last_read_seq"},
            "private_messages": {
                "conversation_id", "seq", "sender_id", "client_token", "body", "created_utc",
            },
        }
        for table, columns in expected.items():
            found = conn.execute("""
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
            """, (table,)).fetchall()
            if {r["column_name"] for r in found} != columns:
                raise RuntimeError("Unexpected messaging schema; migration rolled back.")
    print("Local messaging tables and indexes installed. No existing tables altered.")


def test_messages(conn):
    from flask import Flask, abort, request, session
    from flask_login import LoginManager, UserMixin
    from unittest.mock import patch
    import private_messages_db as db
    from private_messages_routes import private_messages_bp

    passed = 0

    def check(label, condition):
        nonlocal passed
        if not condition:
            raise AssertionError("FAIL: " + label)
        passed += 1
        print("PASS: " + label)

    def rejects(label, exc, action):
        try:
            action()
        except exc:
            check(label, True)
        else:
            check(label, False)

    # Test accounts, profiles and messages exist only in this transaction.
    a, b, outsider = [uuid4().hex for _ in range(3)]
    for user_id in (a, b, outsider):
        conn.execute("""
            INSERT INTO users (id, email, password_hash)
            VALUES (%s, %s, 'disabled-messaging-test-account')
        """, (user_id, user_id + "@example.invalid"))
        conn.execute("""
            INSERT INTO profiles (id, owner_id, display_name)
            VALUES (%s, %s, 'Messaging test account')
        """, (uuid4().hex, user_id))
    friendship_id = uuid4().hex
    conn.execute("""
        INSERT INTO friendships (id, requester_id, recipient_id, status)
        VALUES (%s, %s, %s, 'pending')
    """, (friendship_id, a, b))

    @contextmanager
    def test_connection():
        yield conn

    def set_status(status):
        conn.execute("UPDATE friendships SET status = %s WHERE id = %s", (status, friendship_id))

    with patch.object(db, "database_connection", test_connection):
        rejects("Pending friendships cannot open conversations",
                db.FriendshipRequired, lambda: db.open_conversation(a, b))
        rejects("Non-friends cannot open conversations",
                db.FriendshipRequired, lambda: db.open_conversation(a, outsider))
        rejects("Self-conversation rejected",
                db.InvalidMessage, lambda: db.open_conversation(a, a))
        set_status("accepted")
        thread = db.open_conversation(a, b)["id"]
        check("Both friends open the same conversation",
              db.open_conversation(b, a)["id"] == thread)
        check("Empty thread excluded from inbox",
              db.list_conversations(a)["items"] == [])
        check("Empty thread can be read by its participants",
              db.read_messages(b, thread)["items"] == [])
        rejects("Outsider cannot read by guessing conversation id",
                db.MessageUnavailable, lambda: db.read_messages(outsider, thread))
        rejects("Outsider cannot send to a guessed conversation",
                db.MessageUnavailable,
                lambda: db.send_message(outsider, thread, "unauthorized", uuid4().hex))
        rejects("Outsider cannot mark as read",
                db.MessageUnavailable, lambda: db.mark_read(outsider, thread, 0))
        rejects("Blank message rejected",
                db.InvalidMessage, lambda: db.send_message(a, thread, "  ", uuid4().hex))
        rejects("Oversize message rejected",
                db.InvalidMessage, lambda: db.send_message(a, thread, "x" * 4001, uuid4().hex))
        token = uuid4().hex
        first, new = db.send_message(a, thread, "Test message 🙌", token)
        check("First send stored with correct author", new and first["seq"] == 1
              and first["sender_id"] == a)
        duplicate, new = db.send_message(a, thread, "Test message 🙌", token)
        check("Retry returns same message without a duplicate",
              not new and duplicate["seq"] == 1)
        rejects("Retry token cannot silently change message text",
                db.InvalidMessage, lambda: db.send_message(a, thread, "different", token))
        check("Recipient sees unread, sender does not",
              db.list_conversations(b)["items"][0]["unread"]
              and not db.list_conversations(a)["items"][0]["unread"])
        check("Header unread indicator is participant-scoped",
              db.has_unread_messages(b) and not db.has_unread_messages(a)
              and not db.has_unread_messages(outsider))
        check("Initial history uses authorized peer display name",
              db.read_messages(b, thread)["display_name"] == "Messaging test account")
        check("Outsider inbox does not reveal the conversation",
              db.list_conversations(outsider)["items"] == [])
        check("History read does not silently mark read",
              db.read_messages(b, thread)["items"][0]["body"] == "Test message 🙌"
              and db.list_conversations(b)["items"][0]["unread"])
        check("Read acknowledgement clears recipient unread",
              db.mark_read(b, thread, 1) == 1
              and not db.list_conversations(b)["items"][0]["unread"])
        check("Header unread indicator clears after acknowledgement",
              not db.has_unread_messages(b))
        check("Read acknowledgement does not move backwards",
              db.mark_read(b, thread, 0) == 1)
        rejects("Future sequence acknowledgement rejected",
                db.InvalidMessage, lambda: db.mark_read(b, thread, 2))

        for i in range(2, 36):
            message, new = db.send_message(b, thread, f"Message {i}", uuid4().hex)
            check(f"Monotonic message sequence {i}", new and message["seq"] == i)
        latest = db.read_messages(a, thread)
        check("Latest history is bounded to 30 in chronological order",
              [m["seq"] for m in latest["items"]] == list(range(6, 36))
              and latest["has_more"])
        older = db.read_messages(a, thread, before=6)
        check("Older page returns all remaining messages without duplicates",
              [m["seq"] for m in older["items"]] == list(range(1, 6))
              and not older["has_more"])
        catchup = db.read_messages(a, thread, after=0)
        check("Incremental retrieval starts from the oldest unseen sequence",
              [m["seq"] for m in catchup["items"]] == list(range(1, 31))
              and catchup["has_more"])
        check("Incremental next page has no gaps",
              [m["seq"] for m in db.read_messages(a, thread, after=30)["items"]]
              == list(range(31, 36)))
        rejects("Ambiguous cursor rejected", db.InvalidMessage,
                lambda: db.read_messages(a, thread, before=6, after=0))
        set_status("removed")
        check("Former friends can still read history but cannot send",
              not db.read_messages(a, thread)["can_send"]
              and len(db.read_messages(b, thread)["items"]) == 30)
        rejects("Removed friendship prevents sending",
                db.FriendshipRequired,
                lambda: db.send_message(a, thread, "removed", uuid4().hex))
        rejects("Removed friendship prevents opening a new thread",
                db.FriendshipRequired, lambda: db.open_conversation(a, b))
        set_status("accepted")
        check("Reaccepted friends retain their history",
              db.open_conversation(a, b)["id"] == thread)

        # Minimal Flask harness. Install the exact existing global CSRF and
        # security hooks without importing or activating the intelligence app.
        app = Flask("private_messages_test")
        app.secret_key = secrets.token_hex(32)
        app.config["TESTING"] = True
        login = LoginManager(app)

        class TestUser(UserMixin):
            def __init__(self, user_id):
                self.id = user_id

        @login.user_loader
        def load_user(user_id):
            return TestUser(user_id) if user_id in (a, b, outsider) else None

        tree = ast.parse((HERE / "webapp.py").read_text())
        selected = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name in {"protect_post_requests", "security_headers"}]
        if len(selected) != 2:
            raise AssertionError("Expected security hooks missing.")
        exec(compile(ast.Module(body=selected, type_ignores=[]), "<security-hooks>", "exec"),
             dict(app=app, request=request, session=session, secrets=secrets, abort=abort))
        app.register_blueprint(private_messages_bp)
        client = app.test_client()
        base = "/api/messages/conversations"
        url = f"{base}/{thread}/messages"
        check("Unauthenticated inbox request rejected", client.get(base).status_code == 401)
        check("Unauthenticated unread indicator rejected",
              client.get("/api/messages/unread").status_code == 401)

        def authenticate(user_id):
            with client.session_transaction() as state:
                state.clear()
                state["_user_id"] = user_id
                state["_fresh"] = True
                state["_csrf_token"] = "local-test-token"

        authenticate(outsider)
        check("HTTP outsider history denied", client.get(url).status_code == 404)
        check("HTTP outsider unread indicator reveals no other account messages",
              client.get("/api/messages/unread").json == {"success": True, "unread": False})
        check("HTTP outsider send denied",
              client.post(url, data={"_csrf_token": "local-test-token",
                                    "body": "unauthorized", "client_token": uuid4().hex}).status_code == 404)
        authenticate(a)
        check("HTTP POST requires original CSRF token",
              client.post(url, data={"body": "no csrf", "client_token": uuid4().hex}).status_code == 403)
        response = client.post(url, data={"_csrf_token": "local-test-token",
                                        "body": "<script>text only</script>",
                                        "sender_id": outsider, "client_token": uuid4().hex})
        check("HTTP send uses authenticated sender, never client sender_id",
              response.status_code == 201 and response.json["message"]["sender_id"] == a)
        response = client.get(url)
        check("Private message response is non-cacheable", "no-store" in response.headers["Cache-Control"])
        check("HTTP invalid pagination rejected", client.get(url + "?after=abc").status_code == 400)
        check("HTTP inbox paginated and successful", client.get(base + "?limit=1").status_code == 200)
        check("HTTP read acknowledgement successful",
              client.post(f"{base}/{thread}/read",
                          data={"_csrf_token": "local-test-token", "through": "35"}).status_code == 200)
        conn.execute("DELETE FROM users WHERE id = %s", (b,))
        check("Account deletion cascades conversation and message rows",
              conn.execute("SELECT COUNT(*) AS count FROM message_conversations WHERE id = %s",
                           (thread,)).fetchone()["count"] == 0
              and conn.execute("SELECT COUNT(*) AS count FROM private_messages WHERE conversation_id = %s",
                               (thread,)).fetchone()["count"] == 0)

    print(f"Messaging verification: {passed} checks passed.")


def verify():
    with verified_local_connection() as conn:
        try:
            test_messages(conn)
        finally:
            conn.rollback()
            print("Rolled back every test record. Existing account data untouched.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--migrate-local", action="store_true")
    mode.add_argument("--verify-local", action="store_true")
    args = parser.parse_args()
    if args.migrate_local:
        migrate()
    else:
        verify()


if __name__ == "__main__":
    main()
