"""Rollback-only local verification of the social notification query and API."""
from contextlib import contextmanager, ExitStack
from unittest.mock import patch
from uuid import uuid4
from private_messages_local import verified_local_connection


def verify(conn):
    import social_notifications as alerts
    import private_messages_db as messages
    import account_blocks_db as blocks
    import friends_db as friends
    from social_notifications_routes import social_notifications_bp
    from flask import Flask
    from flask_login import LoginManager, UserMixin

    checks = 0

    def check(label, condition):
        nonlocal checks
        if not condition:
            raise AssertionError("FAIL: " + label)
        checks += 1
        print("PASS: " + label)

    def user():
        u = uuid4().hex
        conn.execute("""
            INSERT INTO users (id, email, password_hash)
            VALUES (%s, %s, 'disabled-alert-test')
        """, (u, u + "@example.invalid"))
        conn.execute("""
            INSERT INTO profiles (id, owner_id, display_name)
            VALUES (%s, %s, %s)
        """, (uuid4().hex, u, "Alert test " + u[:6]))
        return u

    def relation(a, b, status):
        f = uuid4().hex
        conn.execute("""
            INSERT INTO friendships (id, requester_id, recipient_id, status)
            VALUES (%s, %s, %s, %s)
        """, (f, a, b, status))
        return f

    @contextmanager
    def fixture_conn():
        yield conn

    a, b, c, d, outsider = [user() for _ in range(5)]
    with ExitStack() as stack:
        for module in (alerts, messages, blocks, friends):
            stack.enter_context(patch.object(module, "database_connection", fixture_conn))
        check("No activity yields zero alerts",
              alerts.read_social_notifications(a) == {"unread_threads": 0, "friend_requests": 0})
        relation(a, b, "accepted")
        incoming = relation(c, a, "pending")
        relation(a, d, "pending")
        thread = messages.open_conversation(a, b)["id"]
        messages.send_message(a, thread, "Outgoing test", uuid4().hex)
        check("Own outgoing messages do not create alerts",
              alerts.read_social_notifications(a)["unread_threads"] == 0)
        check("Outgoing message notifies recipient",
              alerts.read_social_notifications(b)["unread_threads"] == 1)
        check("Only incoming friend request counted",
              alerts.read_social_notifications(a)["friend_requests"] == 1
              and alerts.read_social_notifications(c)["friend_requests"] == 0)
        messages.send_message(b, thread, "Private message content", uuid4().hex)
        messages.send_message(b, thread, "Second private message", uuid4().hex)
        summary = alerts.read_social_notifications(a)
        check("Multiple messages from one conversation count once",
              summary == {"unread_threads": 1, "friend_requests": 1})
        detail = alerts.read_social_notifications(a, details=True)
        check("Detail includes exact unread thread",
              detail["messages"][0]["thread_id"] == thread)
        check("Detail includes incoming request only",
              detail["requests"][0]["friendship_id"] == incoming)
        check("Neither count nor detail exposes private message bodies or email",
              "Private message content" not in str(detail) and "@example.invalid" not in str(detail))
        check("Unrelated user sees no notifications",
              alerts.read_social_notifications(outsider, details=True) ==
              {"unread_threads": 0, "friend_requests": 0, "messages": [], "requests": []})
        check("Reading notification panel does not acknowledge the message",
              alerts.read_social_notifications(a)["unread_threads"] == 1)
        messages.mark_read(a, thread, 3)
        check("Read acknowledgement clears message alert",
              alerts.read_social_notifications(a)["unread_threads"] == 0)
        check("Accepting request clears notification",
              friends.update_friendship(a, incoming, "accept")["success"]
              and alerts.read_social_notifications(a)["friend_requests"] == 0)
        messages.send_message(b, thread, "Unread before block", uuid4().hex)
        blocks.block_account(a, b)
        check("Blocking removes active alerts without deleting messages",
              alerts.read_social_notifications(a)["unread_threads"] == 0
              and alerts.read_social_notifications(b)["unread_threads"] == 0
              and len(messages.read_messages(a, thread)["items"]) == 4)
        # Exercise pagination bounds through disposable account pairs.
        for _ in range(6):
            peer = user()
            relation(a, peer, "accepted")
            t = messages.open_conversation(a, peer)["id"]
            messages.send_message(peer, t, "Fixture", uuid4().hex)
            relation(user(), a, "pending")
        data = alerts.read_social_notifications(a, details=True)
        check("Full counts, bounded to five details per category",
              data["unread_threads"] == 6 and data["friend_requests"] == 6
              and len(data["messages"]) == 5 and len(data["requests"]) == 5)

        app = Flask(__name__)
        app.secret_key = "local-alert-verification-only"
        login = LoginManager(app)

        class TestUser(UserMixin):
            def __init__(self, user_id):
                self.id = user_id

        @login.user_loader
        def load_user(user_id):
            return TestUser(user_id)

        app.register_blueprint(social_notifications_bp)
        client = app.test_client()
        check("Anonymous notification request rejected", client.get("/api/notifications/social").status_code == 401)
        with client.session_transaction() as session:
            session["_user_id"] = outsider
            session["_fresh"] = True
        result = client.get("/api/notifications/social?details=1&user_id=" + a)
        check("HTTP scope follows authenticated account only",
              result.status_code == 200 and result.json["unread_threads"] == 0
              and result.json["friend_requests"] == 0)
        check("Notification response is private and non-cacheable",
              result.headers["Cache-Control"] == "private, no-store")
        check("Invalid detail parameter rejected",
              client.get("/api/notifications/social?details=maybe").status_code == 400)
        check("Endpoint is read-only",
              client.post("/api/notifications/social").status_code == 405)
    print(f"Notification verification: {checks} checks passed.")


if __name__ == "__main__":
    with verified_local_connection() as conn:
        try:
            conn.execute("SET LOCAL statement_timeout = '30s'")
            verify(conn)
        finally:
            conn.rollback()
    print("All fixture records rolled back. Existing data untouched.")
