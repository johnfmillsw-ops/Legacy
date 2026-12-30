"""Explicit, local-only preparation and migration for Legacy Philosophers."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

import psycopg
from psycopg import sql, errors
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from dotenv import dotenv_values, set_key

BRANCH = "legacy-philosophers"
SOURCE = "legacy_research"
TARGET = "legacy_philosophers"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TABLES = (
    "philosopher_catalog", "philosopher_aliases", "philosopher_assets",
    "philosopher_questions", "journal_philosophy_guides",
    "journal_philosophy_conversations", "journal_philosophy_turns",
)
PROTECTED = (
    "users", "profiles", "journals", "journal_entries", "structured_memories",
    "knowledge_documents", "knowledge_chunks", "personality_memory_assessments",
    "personality_formulations",
)


def stop(message):
    raise SystemExit("STOP: " + message)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def guard():
    if git("branch", "--show-current") != BRANCH or Path(git("rev-parse", "--show-toplevel")) != ROOT:
        stop("Run from the separate legacy-philosophers worktree.")
    for variable in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS"):
        if os.environ.get(variable):
            stop("Unset " + variable + " before running this local-only tool.")


def local_dsn(env_file, allowed_databases, target):
    if not env_file.is_file() or env_file.is_symlink():
        stop("Expected a regular local .env file.")
    raw = dotenv_values(env_file, interpolate=False).get("DATABASE_URL")
    if not raw:
        stop("DATABASE_URL missing from the local .env file.")
    try:
        config = conninfo_to_dict(raw)
    except psycopg.Error:
        stop("Invalid local DATABASE_URL.")
    if config.get("dbname") not in allowed_databases:
        stop("Unexpected DATABASE_URL database; no connection attempted.")
    if config.get("host", "") not in ("", "localhost", "127.0.0.1", "::1"):
        stop("DATABASE_URL is not local; no connection attempted.")
    if config.get("port", "") not in ("", "5432"):
        stop("DATABASE_URL port is not the verified local port 5432.")
    if any(config.get(x) for x in ("service", "hostaddr", "options")):
        stop("Unexpected connection routing options; no connection attempted.")
    allowed = {"dbname", "host", "port", "user", "password", "sslmode",
               "connect_timeout", "application_name", "service", "hostaddr", "options"}
    if set(config) - allowed:
        stop("Unrecognized database connection options; no connection attempted.")
    for key in ("service", "hostaddr", "options"):
        config.pop(key, None)
    config.update(dbname=target, host="127.0.0.1", port="5432", connect_timeout="10")
    return make_conninfo(**config)


def connect(dsn, expected, autocommit=False):
    conn = psycopg.connect(dsn, autocommit=autocommit)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), inet_server_addr()::text, inet_server_port()")
            name, address, port = cur.fetchone()
            if name != expected or address not in ("127.0.0.1", "127.0.0.1/32") or port != 5432:
                stop("Database connection identity verification failed.")
        if not autocommit:
            conn.rollback()
        return conn
    except BaseException:
        conn.close()
        raise


def counts(cur):
    result = {}
    for table in PROTECTED:
        cur.execute(sql.SQL("SELECT COUNT(*) FROM public.{}").format(sql.Identifier(table)))
        result[table] = cur.fetchone()[0]
    return result


def existing_tables(cur):
    result = set()
    for table in TABLES:
        cur.execute("SELECT to_regclass(%s)", ("public." + table,))
        if cur.fetchone()[0] is not None:
            result.add(table)
    return result


def config_path():
    # Match the usual dotenv search from src upward, refusing ambiguous config.
    paths = [p for p in (HERE / ".env", ROOT / ".env") if p.exists() or p.is_symlink()]
    if len(paths) > 1:
        stop("Both worktree .env files exist; resolve the ambiguity first.")
    return paths[0] if paths else ROOT / ".env"


def prepare():
    destination = config_path()
    if destination.exists() or destination.is_symlink():
        dsn = local_dsn(destination, {TARGET}, TARGET)
        with connect(dsn, TARGET) as conn:
            with conn.cursor() as cur:
                counts(cur)
        print("Existing isolated worktree configuration verified; no clone or overwrite.")
        return

    original = Path.home() / "Desktop" / "Legacy Intelligence"
    candidates = [p for p in (original / "src" / ".env", original / ".env") if p.is_file()]
    if not candidates:
        stop("Original local .env not found in Desktop/Legacy Intelligence.")
    if len(candidates) > 1:
        stop("Two original .env files found; identify which is used before copying.")
    source_env = candidates[0]
    source_dsn = local_dsn(source_env, {"legacy_intelligence", SOURCE}, SOURCE)
    admin_dsn = local_dsn(source_env, {"legacy_intelligence", SOURCE}, "postgres")
    target_dsn = local_dsn(source_env, {"legacy_intelligence", SOURCE}, TARGET)
    try:
        subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", ".env"], check=True)
    except subprocess.CalledProcessError:
        stop("New .env is not ignored by Git.")
    with connect(source_dsn, SOURCE) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            before = counts(cur)
            if existing_tables(cur):
                stop("Source is not an unmodified research database.")
    # Stage a private config file before creating the database. Nothing in
    # the original worktree is written. The new file is installed atomically.
    fd, tmp_name = tempfile.mkstemp(prefix=".philosopher-setup-", suffix=".env", dir=ROOT)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(source_env.read_bytes())
        set_key(str(tmp), "DATABASE_URL", target_dsn, quote_mode="always")
        # Avoid automatic personality processing while this branch is under test.
        set_key(str(tmp), "LEGACY_PERSONALITY_ENABLED", "false", quote_mode="always")
        if conninfo_to_dict(local_dsn(tmp, {TARGET}, TARGET)) != conninfo_to_dict(target_dsn):
            stop("Staged environment verification failed.")
        with connect(admin_dsn, "postgres", autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TARGET,))
                if cur.fetchone():
                    stop("Target database already exists without verified worktree config. No overwrite.")
                cur.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = %s", (SOURCE,))
                if cur.fetchone()[0]:
                    stop("Stop the old local app using legacy_research and retry.")
                cur.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(TARGET), sql.Identifier(SOURCE)))
        with connect(target_dsn, TARGET) as conn:
            with conn.cursor() as cur:
                if counts(cur) != before:
                    stop("Clone counts differ. Target preserved for investigation; no config installed.")
        # Exclusive install, never replace an existing .env.
        os.link(tmp, destination)
        print("Created isolated local database:", TARGET)
        print("Copied local configuration into this worktree. Personality background processing disabled for testing.")
        for table, count in before.items():
            print(f"  {table}: {count}")
        print("Original local databases and live Render database untouched.")
    finally:
        if tmp.exists():
            tmp.unlink()


def target_conn():
    return connect(local_dsn(config_path(), {TARGET}, TARGET), TARGET)


def migrate():
    migration = HERE / "philosopher_journals_migration.sql"
    with target_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public, pg_catalog")
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '30s'")
            before = counts(cur)
            existing = existing_tables(cur)
            if existing == set(TABLES):
                print("All seven tables already exist. Run --verify-local; no migration repeated.")
                return
            if existing:
                stop("Partial philosopher schema exists. No changes made.")
            cur.execute(migration.read_text(encoding="utf-8"))
            if existing_tables(cur) != set(TABLES) or before != counts(cur):
                stop("Migration verification failed; transaction rolled back.")
    print("Seven additive philosopher tables installed in legacy_philosophers.")
    print("Protected existing table counts unchanged. No AI or model changes.")


def verify():
    conn = target_conn()
    checks = 0
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public, pg_catalog")
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '30s'")
            if existing_tables(cur) != set(TABLES):
                stop("Run --migrate-local first.")
            before = counts(cur)
            def check(condition, label):
                nonlocal checks
                if not condition:
                    raise AssertionError(label)
                checks += 1
                print("PASS:", label)
            def reject(statement, params, label, exception):
                try:
                    with conn.transaction():
                        cur.execute(statement, params)
                except exception:
                    check(True, label)
                else:
                    raise AssertionError(label + " (unexpectedly accepted)")
            key = "test-" + uuid4().hex
            other = "test-" + uuid4().hex
            cur.execute(
                """INSERT INTO philosopher_catalog
                   (id, display_name, death_year, historical_reference, review_state, reviewed_utc, reviewed_by)
                   VALUES (%s, 'Test historical guide', 1600, 'Fixture', 'approved', NOW(), 'rollback test')""", (key,))
            cur.execute("""INSERT INTO philosopher_catalog
                   (id,display_name,review_state,reviewed_utc,reviewed_by)
                   VALUES (%s,'Owner selection','approved',NOW(),'rollback test')""", (other,))
            check(cur.rowcount == 1, "Owner selection needs no dates, source or occupation")
            cur.execute("UPDATE philosopher_catalog SET death_year=2020 WHERE id=%s",(other,))
            check(cur.rowcount == 1, "Dates are optional descriptive metadata")
            reject("INSERT INTO philosopher_catalog (id,display_name,review_state) VALUES (%s,'Unreviewed','approved')",
                   ("test-"+uuid4().hex,), "Approval requires a recorded review", errors.CheckViolation)
            cur.execute("INSERT INTO philosopher_aliases VALUES (%s, %s)", (key, key))
            reject("INSERT INTO philosopher_aliases VALUES (%s, %s)", (key, key), "Alias uniqueness", errors.UniqueViolation)
            cur.execute("INSERT INTO philosopher_assets (philosopher_id, kind, language) VALUES (%s, 'portrait', 'und')", (key,))
            cur.execute("INSERT INTO philosopher_assets (philosopher_id, kind, language) VALUES (%s, 'questions', 'en'), (%s, 'questions', 'es')", (key,key))
            reject("INSERT INTO philosopher_assets (philosopher_id, kind, language) VALUES (%s, 'portrait', 'und')", (key,), "One shared portrait per philosopher", errors.UniqueViolation)
            reject("INSERT INTO philosopher_assets (philosopher_id, kind, language) VALUES (%s, 'questions', 'en')", (key,), "One shared question bank per language", errors.UniqueViolation)
            reject("UPDATE philosopher_assets SET state='generating' WHERE philosopher_id=%s AND kind='portrait'", (key,), "Generation requires a lease", errors.CheckViolation)
            reject("UPDATE philosopher_assets SET state='ready' WHERE philosopher_id=%s AND kind='portrait'", (key,), "Ready portrait requires asset metadata", errors.CheckViolation)
            reject("UPDATE philosopher_assets SET review_state='approved' WHERE philosopher_id=%s AND kind='questions'", (key,), "Missing question bank cannot be approved", errors.CheckViolation)
            qid = uuid4().hex
            cur.execute("INSERT INTO philosopher_questions (id, philosopher_id, language, ordinal, question) VALUES (%s,%s,'en',1,'What matters most?')", (qid,key))
            reject("INSERT INTO philosopher_questions (id, philosopher_id, language, ordinal, question) VALUES (%s,%s,'en',101,'Invalid')", (uuid4().hex,key), "Question bank bounded to 100 positions", errors.CheckViolation)
            reject("INSERT INTO philosopher_questions (id, philosopher_id, language, ordinal, question) VALUES (%s,%s,'en',2,' WHAT MATTERS MOST? ')", (uuid4().hex,key), "Duplicate normalized question rejected", errors.UniqueViolation)
            cur.execute("UPDATE philosopher_assets SET state='ready', review_state='approved', reviewed_by='rollback test', reviewed_utc=NOW() WHERE philosopher_id=%s AND kind='questions' AND language='en'", (key,))
            cur.execute("SELECT id FROM profiles ORDER BY id LIMIT 2")
            profiles = [row[0] for row in cur.fetchall()]
            if len(profiles) < 2:
                stop("At least two existing local test profiles required for the rollback verification.")
            j1, j2, e1, e2 = (uuid4().hex for _ in range(4))
            cur.execute("INSERT INTO journals (id, profile_id, title) VALUES (%s,%s,'Fixture'),(%s,%s,'Fixture')", (j1,profiles[0],j2,profiles[1]))
            cur.execute("INSERT INTO journal_entries (id, journal_id) VALUES (%s,%s),(%s,%s)", (e1,j1,e2,j2))
            cur.execute("INSERT INTO journal_philosophy_guides (journal_id, philosopher_id, mode, language) VALUES (%s,%s,'guided','en'),(%s,%s,'conversational','en')", (j1,key,j2,key))
            cur.execute("INSERT INTO journal_philosophy_conversations (entry_id, philosopher_id, mode, language) VALUES (%s,%s,'guided','en'),(%s,%s,'conversational','en')", (e1,key,e2,key))
            check(True, "Two separate journals can use the same catalog")
            insert = """INSERT INTO journal_philosophy_turns
                (entry_id, philosopher_id, mode, language, sequence, role, source, content, question_id, request_token)
                VALUES (%s,%s,%s,'en',%s,%s,%s,%s,%s,%s)"""
            guide = (e1,key,"guided",1,"guide","curated","What matters most?",qid,"q1")
            answer = (e1,key,"guided",2,"user","user","My answer.",None,"a1")
            cur.execute(insert, guide)
            cur.execute(insert, answer)
            reject(insert, (e1,key,"guided",3,"guide","generated","AI text",None,"a2"), "Guided mode cannot store generated replies", errors.CheckViolation)
            reject(insert, (e1,key,"guided",3,"user","curated","False author",qid,"a2"), "Guide text cannot be labeled as human input", errors.CheckViolation)
            reject(insert, (e1,key,"guided",3,"user","user","Retry",None,"a1"), "Retry token is unique within a conversation", errors.UniqueViolation)
            cur.execute("SELECT 1 FROM pg_constraint WHERE conrelid='public.journal_philosophy_turns'::regclass AND conname='philosopher_turn_conversation_identity'")
            if cur.fetchone():
                cur.execute(insert, (e1,key,"conversational",3,"guide","generated","Mixed mode",None,"a2"))
                check(True, "Mixed-mode turns retain their individual modes")
            else:
                reject(insert, (e1,key,"conversational",3,"guide","generated","Mismatch",None,"a2"), "Turn cannot change the conversation mode", errors.ForeignKeyViolation)
            cur.execute(insert, (e2,key,"conversational",1,"guide","generated","A follow-up?",None,"q1"))
            check(True, "Conversational mode can retain a generated guide reply")
            cur.execute("SELECT content FROM journal_philosophy_turns WHERE entry_id=%s AND role='user' ORDER BY sequence", (e1,))
            check(cur.fetchall() == [("My answer.",)], "Human journal responses remain distinguishable from guide text")
            cur.execute("SELECT content,status,allow_ai_processing FROM journal_entries WHERE id=%s", (e1,))
            check(cur.fetchone() == ("","draft",False), "Transcript does not publish or modify original journal entry")
            cur.execute("DELETE FROM journals WHERE id=%s", (j1,))
            cur.execute("SELECT COUNT(*) FROM journal_philosophy_turns WHERE entry_id=%s", (e1,))
            check(cur.fetchone()[0] == 0, "Journal deletion cascades its transcript")
            cur.execute("SELECT COUNT(*) FROM journal_philosophy_turns WHERE entry_id=%s", (e2,))
            check(cur.fetchone()[0] == 1, "Other journal transcript is retained")
            cur.execute("DELETE FROM journals WHERE id=%s", (j2,))
            check(before == counts(cur), "Protected existing table counts restored")
        conn.rollback()
        print(f"Philosopher foundation: {checks} checks passed. All fixture records rolled back.")
    finally:
        conn.rollback()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare-local", action="store_true")
    group.add_argument("--migrate-local", action="store_true")
    group.add_argument("--verify-local", action="store_true")
    args = parser.parse_args()
    guard()
    if args.prepare_local:
        prepare()
    elif args.migrate_local:
        migrate()
    else:
        verify()


if __name__ == "__main__":
    main()
