"""Explicitly local migration; all integration test fixtures are rolled back."""
import argparse
from contextlib import contextmanager, ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from private_messages_local import verified_local_connection

HERE = Path(__file__).resolve().parent


def migrate():
    with verified_local_connection() as conn:
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        conn.execute((HERE / "account_blocks_migration.sql").read_text())
        rows = conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'account_blocks'
        """).fetchall()
        if {r["column_name"] for r in rows} != {
            "blocker_id", "blocked_id", "blocked_utc", "unblocked_utc"
        }:
            raise RuntimeError("Unexpected block schema; migration rolled back.")
    print("Local account block table installed. No existing table schema altered.")


def verify(conn):
    import account_blocks_db as blocks
    import friends_db as friends
    import private_messages_db as messages
    import memory_perspectives_db as perspectives
    from flask import Flask, abort, request, session
    from flask_login import LoginManager, UserMixin
    from account_blocks_routes import account_blocks_bp
    import friend_guidance_consent as consent
    import guidance_jobs
    from friend_guidance_consent import load_guidance_accounts
    count = 0

    def check(label, value):
        nonlocal count
        if not value:
            raise AssertionError("FAIL: " + label)
        count += 1
        print("PASS: " + label)

    def denies(label, error, fn):
        try:
            fn()
        except error:
            check(label, True)
        else:
            check(label, False)

    def scalar(sql, args):
        return next(iter(conn.execute(sql, args).fetchone().values()))

    a, b, c, d = (uuid4().hex for _ in range(4))
    ids = {u: uuid4().hex for u in (a, b, c, d)}
    for u, p in ids.items():
        conn.execute("INSERT INTO users (id,email,password_hash) VALUES (%s,%s,'disabled-block-test')",
                     (u, u + "@example.invalid"))
        conn.execute("INSERT INTO profiles (id,owner_id,display_name) VALUES (%s,%s,'Block test')", (p, u))
    ab, ac = uuid4().hex, uuid4().hex
    for f, u in ((ab, b), (ac, c)):
        conn.execute("INSERT INTO friendships (id,requester_id,recipient_id,status) VALUES (%s,%s,%s,'accepted')",
                     (f, a, u))

    # Real schema, pair-scoped disposable references. No model processing.
    j, j2 = uuid4().hex, uuid4().hex
    for journal, owner in ((j, a), (j2, b)):
        conn.execute("INSERT INTO journals (id,profile_id) VALUES (%s,%s)", (journal, ids[owner]))
    for journal, recipient in ((j, b), (j2, a), (j, c)):
        conn.execute("INSERT INTO journal_shares (journal_id,recipient_id) VALUES (%s,%s)", (journal, recipient))
    for owner, recipient in ((a,b),(b,a),(a,c)):
        conn.execute("""
            INSERT INTO memory_shares (id,owner_id,profile_id,recipient_id,source_type,source_id)
            VALUES (%s,%s,%s,%s,'knowledge_entry',%s)
        """, (uuid4().hex, owner, ids[owner], recipient, uuid4().hex))
    pending, accepted, control = uuid4().hex, uuid4().hex, uuid4().hex
    for tag, owner, recipient, state in ((pending,a,b,"pending"),(accepted,b,a,"accepted"),(control,a,c,"accepted")):
        conn.execute("""
            INSERT INTO memory_tags (id,owner_id,profile_id,tagged_user_id,source_type,source_id,status)
            VALUES (%s,%s,%s,%s,'archive_asset',%s,%s)
        """, (tag, owner, ids[owner], recipient, uuid4().hex, state))
    mp = uuid4().hex
    conn.execute("""
        INSERT INTO memory_perspectives (id,owner_id,profile_id,author_id,source_type,source_id,content)
        VALUES (%s,%s,%s,%s,'knowledge_entry',%s,'Original contribution')
    """, (mp,a,ids[a],b,uuid4().hex))
    old_job = uuid4().hex
    conn.execute("""
        INSERT INTO guidance_jobs (id,owner_id,profile_id,friend_id,question,status,answer,completed_utc)
        VALUES (%s,%s,%s,%s,'Fixture question','completed','Fixture answer',NOW())
    """, (old_job,b,ids[b],a))

    @contextmanager
    def test_conn():
        yield conn

    # The fixture transaction already contains setup writes. Suppress only
    # read-only isolation statements in this harness; execute production SQL.
    class FixtureCursor:
        def __init__(self, cursor): self.inner = cursor
        def __enter__(self): return self
        def __exit__(self, *args): self.inner.close()
        def execute(self, sql, *args):
            if isinstance(sql, str) and sql.startswith("SET TRANSACTION ISOLATION LEVEL "):
                return None
            return self.inner.execute(sql, *args)
        def __getattr__(self, name): return getattr(self.inner, name)
    class FixtureConnection:
        def cursor(self): return FixtureCursor(conn.cursor())
    @contextmanager
    def fixture_conn():
        yield FixtureConnection()

    with ExitStack() as stack:
        cur = stack.enter_context(conn.cursor())
        stack.enter_context(patch.object(consent, "remote_processing_allowed", return_value=True))
        stack.enter_context(patch.object(consent, "friend_guidance_allowed", return_value=True))
        stack.enter_context(patch.object(guidance_jobs, "database_connection", fixture_conn))
        for module in (blocks, friends, messages, perspectives):
            stack.enter_context(patch.object(module, "database_connection", test_conn))
        check("Fixture friendship authorizes Friend Guidance before block",
              load_guidance_accounts(cur,b,a) is not None)
        check("Existing Friend Guidance answer accessible before block",
              guidance_jobs.get_friend_guidance_job(old_job,b,ids[b],a)["answer"] == "Fixture answer")
        thread = messages.open_conversation(a,b)["id"]
        messages.send_message(a,thread,"Fixture message",uuid4().hex)
        denies("Unrelated accounts cannot be blocked by guessed ID",
               blocks.BlockUnavailable, lambda: blocks.block_account(a,d))
        denies("Self block rejected", blocks.BlockUnavailable, lambda: blocks.block_account(a,a))
        blocks.block_account(a,b)
        check("Friendship removed", scalar("SELECT status FROM friendships WHERE id=%s",(ab,))=="removed")
        check("Other friendship untouched", scalar("SELECT status FROM friendships WHERE id=%s",(ac,))=="accepted")
        check("Block effective in both directions", blocks.accounts_blocked(cur,b,a))
        check("Only blocker sees own blocked list", len(blocks.list_blocked_accounts(a)["items"])==1 and not blocks.list_blocked_accounts(b)["items"])
        check("Memory grants in both directions revoked; unrelated grant preserved",
              scalar("SELECT count(*) FROM memory_shares WHERE owner_id IN (%s,%s)",(a,b))==1)
        check("Journal grants revoked; other grant and original journals retained",
              scalar("SELECT count(*) FROM journal_shares WHERE journal_id IN (%s,%s)",(j,j2))==1
              and scalar("SELECT count(*) FROM journals WHERE id IN (%s,%s)",(j,j2))==2)
        check("Pending tag cancelled", scalar("SELECT status FROM memory_tags WHERE id=%s",(pending,))=="cancelled")
        check("Accepted tag removed", scalar("SELECT status FROM memory_tags WHERE id=%s",(accepted,))=="removed")
        check("Unrelated tag preserved", scalar("SELECT status FROM memory_tags WHERE id=%s",(control,))=="accepted")
        check("Friend Legacy unavailable both directions", friends.get_friend_legacy(a,b) is None and friends.get_friend_legacy(b,a) is None)
        check("Friend Guidance unavailable both directions", load_guidance_accounts(cur,a,b) is None and load_guidance_accounts(cur,b,a) is None)
        check("Both can read original messages; only blocker sees block state",
              messages.read_messages(a,thread)["blocked_by_me"] and not messages.read_messages(b,thread)["blocked_by_me"]
              and not messages.read_messages(b,thread)["can_send"] and messages.read_messages(b,thread)["items"][0]["body"]=="Fixture message")
        for first, second in ((a,b),(b,a)):
            denies("Blocked send rejected", messages.FriendshipRequired,
                   lambda: messages.send_message(first,thread,"blocked",uuid4().hex))
            check("Blocked friend request rejected",
                  not friends.send_friend_request(first,second+"@example.invalid")["success"])
        check("Blocked contributor cannot edit existing perspective", perspectives.update_memory_perspective(b,mp,"Changed") is None)
        check("Original perspective preserved", scalar("SELECT content FROM memory_perspectives WHERE id=%s",(mp,))=="Original contribution")
        stamp=scalar("SELECT blocked_utc FROM account_blocks WHERE blocker_id=%s AND blocked_id=%s",(a,b))
        blocks.block_account(a,b)
        check("Repeated block is idempotent", stamp==scalar("SELECT blocked_utc FROM account_blocks WHERE blocker_id=%s AND blocked_id=%s",(a,b)))
        blocks.unblock_account(b,a)
        check("Cannot unblock another account's block", blocks.accounts_blocked(cur,a,b))
        blocks.block_account(b,a)
        blocks.unblock_account(a,b)
        check("Reciprocal block remains effective", blocks.accounts_blocked(cur,a,b))
        blocks.unblock_account(b,a)
        check("Both unblocked", not blocks.accounts_blocked(cur,a,b))
        check("Unblock does not restore friendship", scalar("SELECT status FROM friendships WHERE id=%s",(ab,))=="removed")
        check("Unblock does not restore grants", scalar("SELECT count(*) FROM journal_shares WHERE journal_id IN (%s,%s)",(j,j2))==1)
        check("New friend request allowed after unblock", friends.send_friend_request(a,b+"@example.invalid")["success"])
        check("New friend request explicitly accepted", friends.update_friendship(b,ab,"accept")["success"])
        check("Reconnected friends keep prior messages", messages.open_conversation(a,b)["id"]==thread)
        check("Old Friend Guidance retained but cutoff invalidates it",
              scalar("""SELECT EXISTS (SELECT 1 FROM guidance_jobs g JOIN account_blocks ab
                        ON ab.blocked_utc >= g.created_utc AND
                        ((ab.blocker_id=g.owner_id AND ab.blocked_id=g.friend_id)
                        OR (ab.blocker_id=g.friend_id AND ab.blocked_id=g.owner_id))
                        WHERE g.id=%s)""",(old_job,)))
        check("Old Friend Guidance detail remains inaccessible after reconnect",
              guidance_jobs.get_friend_guidance_job(old_job,b,ids[b],a) is None)
        check("Old Friend Guidance history not restored", not guidance_jobs.list_friend_guidance_jobs(b,ids[b],a)["jobs"])
        new_job, running_job = uuid4().hex, uuid4().hex
        conn.execute("""
            INSERT INTO guidance_jobs (id,owner_id,profile_id,friend_id,question,status,answer,created_utc,completed_utc)
            VALUES (%s,%s,%s,%s,'New question','completed','New answer',clock_timestamp(),clock_timestamp())
        """,(new_job,b,ids[b],a))
        conn.execute("""
            INSERT INTO guidance_jobs (id,owner_id,profile_id,friend_id,question,status,created_utc)
            VALUES (%s,%s,%s,%s,'New follow-up','running',clock_timestamp())
        """,(running_job,b,ids[b],a))
        check("New Friend Guidance remains accessible",
              guidance_jobs.get_friend_guidance_job(new_job,b,ids[b],a)["answer"]=="New answer")
        check("New conversation context does not reuse pre-block answers",
              guidance_jobs.load_friend_conversation_context(running_job,b,ids[b],a)
              == [{"question":"New question","answer":"New answer"}])
        blocks.block_account(a,b)
        # HTTP harness: same form-token contract as the existing application.
        app = Flask(__name__)
        app.secret_key = "local-test-only"
        login = LoginManager(app)
        class TestUser(UserMixin):
            def __init__(self, user_id): self.id = user_id
        @login.user_loader
        def get_user(user_id): return TestUser(user_id)
        @app.before_request
        def csrf():
            if request.method == "POST" and request.form.get("_csrf_token") != session.get("csrf"):
                abort(403)
        app.register_blueprint(account_blocks_bp)
        client=app.test_client()
        check("Anonymous blocked list rejected",client.get("/api/blocks/").status_code==401)
        with client.session_transaction() as s:
            s["_user_id"]=b
            s["_fresh"]=True
            s["csrf"]="test-token"
        check("Block API requires CSRF",client.post("/api/blocks/block",data={"peer_id":a}).status_code==403)
        check("API list is caller-scoped",client.get("/api/blocks/").json["items"]==[])
        check("API cannot unblock on behalf of caller-supplied ID",
              client.post("/api/blocks/unblock",data={"peer_id":a,"blocker_id":a,"_csrf_token":"test-token"}).status_code==200
              and blocks.accounts_blocked(cur,a,b))
        check("API rejects unrelated account",client.post("/api/blocks/block",data={"peer_id":d,"_csrf_token":"test-token"}).status_code==404)
    print(f"Account blocking verification: {count} checks passed.")


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--migrate-local",action="store_true")
    mode.add_argument("--verify-local",action="store_true")
    args=parser.parse_args()
    if args.migrate_local:
        migrate()
    else:
        with verified_local_connection() as conn:
            try:
                conn.execute("SET LOCAL statement_timeout = '30s'")
                verify(conn)
            finally:
                conn.rollback()
        print("All test records rolled back. Existing account data untouched.")

if __name__=="__main__":
    main()
