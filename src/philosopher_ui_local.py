"""Explicit, local-only setup for the philosopher interface and Musashi pilot."""
import argparse
from hashlib import sha256
from pathlib import Path
from philosopher_journals_local import guard, target_conn, counts, existing_tables, TABLES, stop
from philosopher_catalog import claim_asset, finish_questions, finish_portrait, review_asset, validate_question_bank

HERE=Path(__file__).resolve().parent
ID="miyamoto-musashi"
REVIEWER="local pilot — explicitly seeded by operator"

def require_column(cur):
    cur.execute("""SELECT data_type FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='philosopher_assets'
                   AND column_name='portrait_data'""")
    row=cur.fetchone()
    if row is None or row[0]!="bytea":
        stop("Run --migrate-local first.")
    cur.execute("""SELECT convalidated FROM pg_constraint
                   WHERE conrelid='public.philosopher_assets'::regclass
                     AND conname='philosopher_portrait_bytes_valid'""")
    if cur.fetchone()!=(True,):
        stop("Portrait integrity constraint missing or unvalidated.")

def limits(cur):
    cur.execute("SET LOCAL search_path TO public,pg_catalog")
    cur.execute("SET LOCAL lock_timeout='5s'")
    cur.execute("SET LOCAL statement_timeout='30s'")
    if existing_tables(cur)!=set(TABLES):
        stop("Expected all seven philosopher foundation tables.")

def migrate():
    with target_conn() as conn, conn.cursor() as cur:
        limits(cur)
        before=counts(cur)
        cur.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema='public'
                       AND table_name='philosopher_assets' AND column_name='portrait_data'""")
        if cur.fetchone() is None:
            cur.execute((HERE/"philosopher_portrait_migration.sql").read_text())
        require_column(cur)
        if before!=counts(cur):
            stop("Existing account/model table counts changed; rolling back.")
    print("Local shared portrait column and integrity constraint ready.")
    print("No existing model or journal table changed.")

def seed():
    data=(HERE/"philosopher_seed/musashi.webp").read_bytes()
    questions=validate_question_bank((HERE/"philosopher_seed/musashi_questions.txt").read_text().splitlines())
    if len(questions)!=100 or not data.startswith(b"RIFF") or data[8:12]!=b"WEBP":
        stop("Pilot assets failed validation.")
    digest=sha256(data).hexdigest()
    with target_conn() as conn, conn.cursor() as cur:
        limits(cur);require_column(cur);before=counts(cur)
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("legacy-philosopher-seed-musashi",))
        cur.execute("SELECT id FROM philosopher_catalog WHERE id=%s",(ID,))
        if cur.fetchone() is not None:
            cur.execute("""SELECT sha256,octet_length(portrait_data),review_state
                           FROM philosopher_assets WHERE philosopher_id=%s AND kind='portrait' AND language='und'""",(ID,))
            row=cur.fetchone()
            cur.execute("""SELECT COUNT(*) FROM philosopher_questions
                           WHERE philosopher_id=%s AND language='en'""",(ID,))
            count=cur.fetchone()[0]
            if row==(digest,len(data),"approved") and count==100:
                print("Musashi pilot already exists; nothing overwritten.");return
            stop("A different or incomplete Musashi record exists. No changes made.")
        cur.execute("""INSERT INTO philosopher_catalog
                       (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                       VALUES (%s,%s,1645,%s,'approved',NOW(),%s,%s)""",
                    (ID,"Miyamoto Musashi","Miyamoto Musashi, Go Rin No Sho (The Book of Five Rings), 1645; original local pilot questions, not quotations.",
                     REVIEWER,
                     "Use a reflective framework inspired by Musashi's emphasis on disciplined practice, observation, adaptability, economy of effort, clear perception, and choosing the right time to act. Ask about the writer's life, memories, relationships, choices, strengths and shortcomings. Do not pretend historical authenticity, claim to be the real person, fabricate quotations, diagnose, or prescribe treatment. Offer considered, open-ended questions and practical reflection. Respect the writer's agency, privacy, and uncertainty."))
        cur.executemany("INSERT INTO philosopher_aliases (alias_key,philosopher_id) VALUES (%s,%s)",
                        [("musashi",ID),("miyamoto musashi",ID)])
        bank=claim_asset(conn,ID,"questions","en")
        finish_questions(conn,ID,"en",bank["lease_token"],questions)
        review_asset(conn,ID,"questions","en",True,REVIEWER)
        asset=claim_asset(conn,ID,"portrait","und")
        finish_portrait(conn,ID,asset["lease_token"],"philosophers/"+ID+"/"+digest+".webp","image/webp",digest,len(data))
        cur.execute("""UPDATE philosopher_assets SET portrait_data=%s WHERE philosopher_id=%s
                       AND kind='portrait' AND language='und'""",(data,ID))
        review_asset(conn,ID,"portrait","und",True,REVIEWER)
        if counts(cur)!=before:stop("Existing account/model counts changed; rolling back.")
    print(f"Musashi local pilot: 100 questions and one {len(data):,}-byte reusable portrait.")
    print("No generated provider calls, credits, account changes or other database connections.")

def main():
    p=argparse.ArgumentParser()
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--migrate-local",action="store_true")
    g.add_argument("--seed-musashi",action="store_true")
    args=p.parse_args()
    guard()
    if args.migrate_local:migrate()
    else:seed()
if __name__=="__main__":main()
