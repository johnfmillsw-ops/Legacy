"""Apply only the reviewed mixed-mode constraint migration to the isolated DB."""
import argparse
from pathlib import Path
from philosopher_journals_local import guard, target_conn, counts, existing_tables, TABLES, stop


def snapshot(cur):
    result = counts(cur)
    for table, order in (
        ("journal_philosophy_guides","journal_id"),
        ("journal_philosophy_conversations","entry_id"),
        ("journal_philosophy_turns","entry_id, sequence"),
    ):
        # Fixed identifiers, read-only checksum; never print journal content.
        cur.execute("SELECT COUNT(*),md5(COALESCE(string_agg(md5(row_to_json(t)::text),'' ORDER BY "+order+"),'')) FROM public."+table+" t")
        result[table] = cur.fetchone()
    return result


def migrate():
    guard()
    with target_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public,pg_catalog")
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='60s'")
            if existing_tables(cur)!=set(TABLES):
                stop("Philosopher foundation is missing.")
            cur.execute("SELECT to_regclass('public.philosopher_paid_turns'),to_regclass('public.philosopher_turn_credits')")
            if None in cur.fetchone():
                stop("Paid philosopher tables are missing.")
            # Prevent a concurrent local web request from changing rows between checks.
            cur.execute("LOCK TABLE public.journal_philosophy_guides,public.journal_philosophy_conversations,public.journal_philosophy_turns IN ACCESS EXCLUSIVE MODE")
            before=snapshot(cur)
            cur.execute(Path(__file__).with_name("philosopher_thread_migration.sql").read_text())
            cur.execute("""SELECT COUNT(*) FROM pg_constraint WHERE conrelid='public.journal_philosophy_turns'::regclass
                AND conname='philosopher_turn_conversation_identity' AND convalidated""")
            if cur.fetchone()[0]!=1 or before!=snapshot(cur):
                stop("Migration verification failed; rolled back.")
    print("Mixed-mode conversation constraint installed in legacy_philosophers.")
    print("All existing transcript rows and protected table counts exactly match.")
    print("No AI calls, production connections, or learning changes made.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--migrate-local",action="store_true",required=True)
    parser.parse_args()
    migrate()
