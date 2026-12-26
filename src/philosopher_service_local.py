"""Rollback-only service tests against the isolated legacy_philosophers DB."""
from uuid import uuid4

import philosopher_catalog as catalog
import philosopher_journals as journals
from philosopher_journals_local import guard, target_conn, existing_tables, TABLES, counts, stop


def verify():
    guard()
    conn = target_conn()
    passed = 0
    def check(condition, label):
        nonlocal passed
        if not condition:
            raise AssertionError(label)
        passed += 1
        print("PASS:",label)
    def reject(fn, exception, label):
        try:
            fn()
        except exception:
            check(True,label)
        else:
            raise AssertionError(label+" (unexpectedly accepted)")

    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public, pg_catalog")
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '30s'")
            if existing_tables(cur) != set(TABLES):
                stop("Install and verify phase one first.")
            before = counts(cur)
            cur.execute("SELECT DISTINCT ON (owner_id) id,owner_id FROM profiles ORDER BY owner_id,id LIMIT 2")
            profiles = cur.fetchall()
            if len(profiles)!=2:
                stop("Two local profiles with distinct account owners are required.")
            p1,o1 = profiles[0]
            p2,o2 = profiles[1]
            ph = "test-"+uuid4().hex
            pending = "test-"+uuid4().hex
            alias = "fixture "+uuid4().hex
            cur.execute(
                """INSERT INTO philosopher_catalog
                   (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                   VALUES (%s,'Fixture philosopher',1645,'Test only','approved',NOW(),'rollback test','Fixture philosophy')""",
                (ph,),
            )
            cur.execute("INSERT INTO philosopher_catalog (id,display_name) VALUES (%s,'Pending fixture')",(pending,))
            cur.execute("INSERT INTO philosopher_aliases VALUES (%s,%s)",(alias,ph))
            check(catalog.find_philosopher(conn,ph)["id"]==ph,"Canonical catalog lookup")
            check(catalog.find_philosopher(conn,"  "+alias.upper()+"  ")["id"]==ph,"Alias normalization uses same philosopher")
            check(catalog.find_philosopher(conn,pending) is None,"Unreviewed philosopher invisible")
            reject(lambda:catalog.claim_asset(conn,pending,"portrait","und"),catalog.CatalogUnavailable,"Pending philosopher cannot claim a paid asset")
            check(catalog.approved_questions(conn,ph,"en")==[],"Missing bank yields no question")
            check(catalog.approved_portrait(conn,ph) is None,"Missing portrait yields no image")
            claim = catalog.claim_asset(conn,ph,"questions","en")
            check(claim["status"]=="claimed","One generation claim for the shared bank")
            check(catalog.claim_asset(conn,ph,"questions","en")=={"status":"in_progress"},"Second request has no generation entitlement")
            reject(lambda:catalog.finish_questions(conn,ph,"en","wrong",["What matters?"]),catalog.CatalogUnavailable,"Wrong lease cannot save generated questions")
            reject(lambda:catalog.finish_questions(conn,ph,"en",claim["lease_token"],["What matters?"," WHAT MATTERS? "]),ValueError,"Duplicate generated questions rejected")
            content = ["What matters most?","What can you change today?","What could you learn?"]
            catalog.finish_questions(conn,ph,"en",claim["lease_token"],content)
            check(catalog.approved_questions(conn,ph,"en")==[],"Unreviewed questions not served")
            check(catalog.claim_asset(conn,ph,"questions","en")=={"status":"awaiting_review"},"Pending review never triggers new generation")
            catalog.review_asset(conn,ph,"questions","en",True,"rollback test")
            bank = catalog.approved_questions(conn,ph,"en")
            check([q["question"] for q in bank]==content,"Approved bank returned in order")
            check(catalog.claim_asset(conn,ph,"questions","en")=={"status":"available"},"Approved bank reused without another lease")
            es_claim = catalog.claim_asset(conn,ph,"questions","es")
            check(es_claim["status"]=="claimed","Separate language can claim its own bank")
            cur.execute(
                """UPDATE philosopher_assets SET lease_expires_utc=NOW()-INTERVAL '1 minute'
                   WHERE philosopher_id=%s AND kind='questions' AND language='es'""",(ph,),
            )
            check(catalog.claim_asset(conn,ph,"questions","es")=={"status":"needs_reconciliation"},"Expired lease does not trigger duplicate generation")
            catalog.fail_asset(conn,ph,"questions","es",es_claim["lease_token"])
            check(catalog.claim_asset(conn,ph,"questions","es")=={"status":"needs_reconciliation"},"Failed provider claim never auto-retries")
            pic = catalog.claim_asset(conn,ph,"portrait","und")
            check(pic["status"]=="claimed","One shared portrait generation entitlement")
            check(catalog.claim_asset(conn,ph,"portrait","und")=={"status":"in_progress"},"Concurrent-style portrait request gets no lease")
            reject(lambda:catalog.finish_portrait(conn,ph,pic["lease_token"],"philosophers/other/p.png","image/png","a"*64,100),ValueError,"Wrong portrait namespace rejected")
            obj = "philosophers/"+ph+"/portrait.webp"
            catalog.finish_portrait(conn,ph,pic["lease_token"],obj,"image/webp","a"*64,100)
            check(catalog.approved_portrait(conn,ph) is None,"Unreviewed portrait not exposed")
            catalog.review_asset(conn,ph,"portrait","und",True,"rollback test")
            check(catalog.approved_portrait(conn,ph)["object_key"]==obj,"Approved portrait metadata reused")
            check(catalog.claim_asset(conn,ph,"portrait","und")=={"status":"available"},"Portrait reused without generation")

            j1,j2,j3,j4 = [uuid4().hex for _ in range(4)]
            for jid,pid in ((j1,p1),(j2,p2),(j3,p1),(j4,p1)):
                cur.execute("INSERT INTO journals (id,profile_id,title) VALUES (%s,%s,'Rollback fixture')",(jid,pid))
            reject(lambda:journals.configure_journal(conn,o2,p1,j1,ph,"guided","en"),PermissionError,"A different account cannot configure a journal")
            journals.configure_journal(conn,o1,p1,j1,ph,"guided","en")
            journals.configure_journal(conn,o2,p2,j2,ph,"guided","en")
            check(journals.configure_journal(conn,o1,p1,j1,ph,"guided","en")["mode"]=="guided","Configuration retry is idempotent")
            reject(lambda:journals.configure_journal(conn,o1,p1,j1,ph,"conversational","en"),journals.JournalStateError,"Existing journal configuration cannot be silently changed")
            journals.configure_journal(conn,o1,p1,j4,ph,"conversational","en")
            entries = [uuid4().hex for _ in range(6)]
            e1,e2,e3,e4,e5,e6 = entries
            for eid,jid in ((e1,j1),(e2,j2),(e3,j1),(e4,j1),(e5,j3),(e6,j4)):
                cur.execute("INSERT INTO journal_entries (id,journal_id) VALUES (%s,%s)",(eid,jid))
            reject(lambda:journals.configure_journal(conn,o1,p1,j3,ph,"guided","en"),journals.JournalStateError,"Existing ordinary journal cannot be converted")
            reject(lambda:journals.start_guided(conn,o2,p1,e1),PermissionError,"Outsider cannot start guessed entry")
            reject(lambda:journals.start_guided(conn,o1,p1,e5),journals.JournalStateError,"Ordinary journal has no philosopher workflow")
            reject(lambda:journals.start_guided(conn,o1,p1,e6),journals.JournalStateError,"Paid mode cannot accidentally invoke guided path")
            a = journals.start_guided(conn,o1,p1,e1)
            check(a["turns"][0]["question_id"]==bank[0]["id"],"First guided question from approved bank")
            check(journals.start_guided(conn,o1,p1,e1)==a,"Repeated start does not consume another question")
            b = journals.start_guided(conn,o2,p2,e2)
            check(b["turns"][0]["question_id"]==bank[0]["id"],"Second account shares the question bank")
            reject(lambda:journals.read_conversation(conn,o2,p1,e1),PermissionError,"Outsider cannot read transcript")
            reject(lambda:journals.answer_guided(conn,o2,p1,e1,1,"Intruder","bad"),PermissionError,"Outsider cannot append response")
            reject(lambda:journals.human_journal_text(conn,o2,p1,e1),PermissionError,"Outsider cannot retrieve human journal text")
            reject(lambda:journals.answer_guided(conn,o1,p1,e1,1,"   ","empty"),ValueError,"Blank answer rejected")
            reply = journals.answer_guided(conn,o1,p1,e1,1,"My first reflection.","one")
            check([x["role"] for x in reply["turns"]]==["guide","user","guide"],"Human answer and next question saved together")
            check(reply["turns"][2]["question_id"]==bank[1]["id"],"Next unused question selected")
            check(journals.answer_guided(conn,o1,p1,e1,1,"My first reflection.","one")==reply,"Retry is idempotent")
            reject(lambda:journals.answer_guided(conn,o1,p1,e1,1,"Changed reflection","one"),journals.JournalStateError,"Retry token cannot change the answer")
            reject(lambda:journals.answer_guided(conn,o1,p1,e1,1,"Stale tab","stale"),journals.JournalStateError,"Stale question reply rejected")
            third = journals.start_guided(conn,o1,p1,e3)
            check(third["turns"][0]["question_id"]==bank[2]["id"],"New entry in same journal avoids previous questions")
            done = journals.answer_guided(conn,o1,p1,e3,1,"My third reflection.","three")
            check(done["questions_exhausted"] and not done["awaiting_answer"],"Exhausted bank ends without any generation")
            journals.answer_guided(conn,o1,p1,e1,3,"My second reflection.","two")
            reject(lambda:journals.start_guided(conn,o1,p1,e4),catalog.CatalogUnavailable,"Exhausted bank cannot open an empty session")
            cur.execute("SELECT 1 FROM journal_philosophy_conversations WHERE entry_id=%s",(e4,))
            check(cur.fetchone() is None,"Failed start leaves no partial session")
            check(journals.human_journal_text(conn,o1,p1,e1)=="My first reflection.\n\nMy second reflection.","Only human-authored text returned for eventual publishing")
            check(len(journals.read_conversation(conn,o2,p2,e2)["turns"])==1,"Other user transcript unchanged")
            cur.execute("SELECT content,status,allow_ai_processing,document_id FROM journal_entries WHERE id=%s",(e1,))
            check(cur.fetchone()==("","draft",False,None),"No publishing, AI indexing or journal text mutation")
            catalog.review_asset(conn,ph,"questions","en",False,"rollback test")
            check(catalog.approved_questions(conn,ph,"en")==[],"Rejected bank removed from future use")
            check(len(journals.read_conversation(conn,o1,p1,e1)["turns"])==4,"Existing conversation remains readable after review change")
            cur.execute("DELETE FROM journals WHERE id=%s",(j1,))
            cur.execute("SELECT COUNT(*) FROM journal_philosophy_turns WHERE entry_id IN (%s,%s)",(e1,e3))
            check(cur.fetchone()[0]==0,"Journal deletion removes only its own transcripts")
            check(len(journals.read_conversation(conn,o2,p2,e2)["turns"])==1,"Other user's transcript retained")
        conn.rollback()
        with conn.cursor() as cur:
            check(counts(cur)==before,"Protected table counts exactly match pre-test values")
            cur.execute("SELECT 1 FROM philosopher_catalog WHERE id=%s",(ph,))
            check(cur.fetchone() is None,"Fixture catalog rolled back")
        conn.rollback()
        print(f"Philosopher services: {passed} checks passed. No provider calls or existing data changes.")
    finally:
        conn.rollback()
        conn.close()


if __name__=="__main__":
    verify()
