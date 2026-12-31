"""Explicit local-only pilot migration and rollback verification. No real AI calls."""
import argparse
from pathlib import Path
from uuid import uuid4
import os
import sys
from types import SimpleNamespace, ModuleType
from unittest.mock import patch
from contextlib import contextmanager

from psycopg.types.json import Jsonb
from philosopher_journals_local import guard, target_conn, counts, stop, existing_tables, TABLES
import philosopher_catalog as catalog
import philosopher_journals as journals
import philosopher_conversation as chat

NEW = ("philosopher_turn_credits", "philosopher_paid_turns")


def table_set(cur):
    found = set()
    for name in NEW:
        cur.execute("SELECT to_regclass(%s)",("public."+name,))
        if cur.fetchone()[0] is not None:
            found.add(name)
    return found


def migrate():
    with target_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public,pg_catalog")
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='30s'")
            if existing_tables(cur) != set(TABLES):
                stop("Philosopher foundation not installed.")
            found = table_set(cur)
            if found == set(NEW):
                print("Paid-turn tables already exist; verify before use.")
                return
            if found:
                stop("Unexpected partial paid-turn schema. No changes made.")
            before = counts(cur)
            cur.execute(Path(__file__).with_name("philosopher_paid_migration.sql").read_text(encoding="utf-8"))
            if table_set(cur) != set(NEW) or counts(cur) != before:
                stop("Migration verification failed; rolled back.")
    print("Two additive pilot credit/request tables installed locally.")
    print("No credits allocated, no existing tables altered, no provider requests.")


def offline_checks(check):
    """Exercise the actual provider adapter using a fake client, never the network."""
    figure = {"display_name":"Fixture philosopher","framework":"Reflect on purpose and values."}
    turns = [{"role":"guide","content":"What matters?"},{"role":"user","content":"My reflection."}]
    messages = chat.build_messages(figure,"en",turns)
    check([m["role"] for m in messages]==["system","assistant","user"],"Base prompt retains system and original dialogue roles")
    check(messages[-1]["content"]=="My reflection.","Latest human response preserved")
    history = [{"role":"user","content":"a"*4000} for _ in range(30)]
    limited = chat.build_messages(figure,"en",history)
    check(sum(len(m["content"]) for m in limited[1:])<=chat.MAX_HISTORY_CHARS,"Prompt history bounded")
    captured=[]
    class FakeClient:
        def with_options(self, **kwargs):
            captured.append(("options",kwargs))
            return self
        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def create(self, **kwargs):
            captured.append(("request",kwargs))
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="A considered reply?",tool_calls=None))])
    fake=ModuleType("llm")
    fake._get_client=lambda:FakeClient()
    fake.DEFAULT_MODEL="offline-test-model"
    with patch.dict(sys.modules,{"llm":fake}),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_PAID_ENABLED":"true"}):
        check(chat._provider_reply(messages)=="A considered reply?","Adapter returns fake provider response")
    check(len([item for item in captured if item[0]=="request"])==1,"Exactly one provider creation call")
    check(captured[0][1]["max_retries"]==0,"SDK automatic retries disabled")
    request=captured[1][1]
    check(request["max_tokens"]==chat.MAX_OUTPUT_TOKENS and "tools" not in request,"Bounded response; no tool access")
    with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_PAID_ENABLED":"false"}):
        try:
            chat._provider_reply(messages)
        except PermissionError:
            check(True,"Disabled paid feature never reaches provider")
        else:
            raise AssertionError("Disabled provider accepted")
    # Exercise dispatch flow with an in-memory transaction/connection factory.
    # The actual SQL claim/finish state transitions are verified separately below.
    captured=[]
    class FakeConn:
        from psycopg.pq import TransactionStatus
        info=SimpleNamespace(transaction_status=TransactionStatus.IDLE)
    @contextmanager
    def fake_connection():
        captured.append("open")
        yield FakeConn()
        captured.append("close")
    def fake_provider(_):
        if captured!=["open","close"]:
            raise AssertionError("Connection was not released before provider.")
        captured.append("provider")
        return "Fake response"
    job={"id":"fake","state":"running"}
    with patch("recall_store.assert_current",return_value=None), \
         patch.object(chat,"_prepare_reply_messages",return_value=messages), \
         patch.object(chat,"claim_turn",return_value={"job":job,"messages":messages,"recall_revision":0}), \
         patch.object(chat,"finish_turn",return_value={"id":"fake","state":"completed"}):
        result=chat.execute_turn(fake_connection,"owner","profile","entry","fake",test_provider=fake_provider)
    check(result["state"]=="completed" and captured==["open","close","provider","open","close"],"Provider mock executes after claim connection releases")
    captured=[]
    with patch.object(chat,"claim_turn",return_value={"job":job,"messages":None}):
        chat.execute_turn(fake_connection,"owner","profile","entry","fake",test_provider=lambda _:captured.append("unexpected"))
    check(captured==["open","close"],"Running request cannot call provider again")
    captured=[]
    def failing_provider(_):
        captured.append("provider")
        raise RuntimeError("Synthetic provider error")
    with patch("recall_store.assert_current",return_value=None), \
         patch.object(chat,"_prepare_reply_messages",return_value=messages), \
         patch.object(chat,"claim_turn",return_value={"job":job,"messages":messages,"recall_revision":0}), \
         patch.object(chat,"finish_turn",return_value={"id":"fake","state":"failed"}) as finish:
        result=chat.execute_turn(fake_connection,"owner","profile","entry","fake",test_provider=failing_provider)
    check(result["state"]=="failed" and captured.count("provider")==1
          and finish.call_args.args[-1] is None,"Provider failure is finalized without retry")
    with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_PAID_ENABLED":"false"}):
        try:
            chat.send_paid_turn(lambda: (_ for _ in ()).throw(AssertionError("DB accessed")),
                                "o","p","e",0,"Text","token",confirmed=True)
        except PermissionError:
            check(True,"Disabled paid send does not reserve a credit or open a database connection")
        else:
            raise AssertionError("Disabled paid send accepted")


def verify():
    conn=target_conn()
    passed=0
    def check(condition,label):
        nonlocal passed
        if not condition:
            raise AssertionError(label)
        passed+=1
        print("PASS:",label)
    def reject(fn, exception, label):
        try:
            fn()
        except exception:
            check(True,label)
        else:
            raise AssertionError(label+" (unexpectedly accepted)")
    try:
        offline_checks(check)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public,pg_catalog")
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='30s'")
            if existing_tables(cur)!=set(TABLES) or table_set(cur)!=set(NEW):
                stop("Run paid migration first.")
            before=counts(cur)
            o1,p1,o2,p2=[uuid4().hex for _ in range(4)]
            consent=Jsonb({"consent":{"has_consent":True,"allow_remote_processing":True}})
            for owner,profile in ((o1,p1),(o2,p2)):
                cur.execute(
                    "INSERT INTO users (id,email,password_hash,created_utc) VALUES (%s,%s,'ROLLBACK_FIXTURE',NOW())",
                    (owner,owner+"@example.invalid"),
                )
                cur.execute(
                    """INSERT INTO profiles (id,owner_id,display_name,created_utc,profile_data)
                       VALUES (%s,%s,'Rollback fixture',NOW(),%s)""",
                    (profile,owner,consent),
                )
            ph="test-"+uuid4().hex
            cur.execute(
                """INSERT INTO philosopher_catalog
                   (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                   VALUES (%s,'Fixture philosopher',1645,'Test only','approved',NOW(),'rollback test','Reflect on values.')""",
                (ph,),
            )
            lease=catalog.claim_asset(conn,ph,"questions","en")["lease_token"]
            catalog.finish_questions(conn,ph,"en",lease,["What are you reflecting on today?"])
            catalog.review_asset(conn,ph,"questions","en",True,"rollback test")
            j1,j2,e1,e2=[uuid4().hex for _ in range(4)]
            for jid,pid,owner,eid in ((j1,p1,o1,e1),(j2,p2,o2,e2)):
                cur.execute("INSERT INTO journals (id,profile_id,title,ai_default_enabled) VALUES (%s,%s,'Rollback fixture',TRUE)",(jid,pid))
                journals.configure_journal(conn,owner,pid,jid,ph,"conversational","en")
                cur.execute("INSERT INTO journal_entries (id,journal_id,ai_preference) VALUES (%s,%s,'inherit')",(eid,jid))
            a=chat.start_conversational(conn,o1,p1,e1)
            check(a["turns"][0]["source"]=="curated","Opening question is free and curated")
            check(chat.start_conversational(conn,o1,p1,e1)==a,"Repeated start adds no turns")
            check(chat.credit_status(conn,o1)["remaining_turns"]==0,"No free credits automatically allocated")
            reject(lambda:chat.reserve_turn(conn,o1,p1,e1,1,"My reflection.","n",confirmed=True),chat.CreditsUnavailable,"No-credit request rejected before saving")
            check(len(journals.read_conversation(conn,o1,p1,e1)["turns"])==1,"Denied request did not add answer")
            cur.execute(
                """INSERT INTO philosopher_turn_credits (user_id,month_utc,allocated_turns)
                   VALUES (%s,date_trunc('month',NOW() AT TIME ZONE 'UTC')::date,5)""",(o1,),
            )
            check(chat.credit_status(conn,o1)["remaining_turns"]==5,"Pilot allocation visible only to authenticated owner")
            reject(lambda:chat.reserve_turn(conn,o1,p1,e1,1,"My reflection.","n"),PermissionError,"Explicit paid confirmation required")
            reject(lambda:chat.reserve_turn(conn,o2,p1,e1,1,"My reflection.","n",confirmed=True),PermissionError,"Outsider cannot reserve against guessed entry")
            cur.execute("UPDATE journal_entries SET ai_preference='private' WHERE id=%s",(e1,))
            reject(lambda:chat.reserve_turn(conn,o1,p1,e1,1,"My reflection.","n",confirmed=True),PermissionError,"Private journal cannot send to AI")
            cur.execute("UPDATE journal_entries SET ai_preference='inherit' WHERE id=%s",(e1,))
            cur.execute("UPDATE profiles SET profile_data=%s WHERE id=%s",(Jsonb({"consent":{"has_consent":True,"allow_remote_processing":False}}),p1))
            reject(lambda:chat.reserve_turn(conn,o1,p1,e1,1,"My reflection.","n",confirmed=True),PermissionError,"Remote consent denial stops debit")
            cur.execute("UPDATE profiles SET profile_data=%s WHERE id=%s",(consent,p1))
            check(chat.credit_status(conn,o1)["remaining_turns"]==5,"All denied requests left credits unchanged")

            def reserve(seq,text,token,retry=False):
                return chat.reserve_turn(conn,o1,p1,e1,seq,text,token,confirmed=True,retry_failed=retry)
            job1=reserve(1,"My reflection.","one")
            check(job1["state"]=="reserved" and chat.credit_status(conn,o1)["remaining_turns"]==4,"One credit reserved before dispatch")
            check(reserve(1,"My reflection.","one")==job1,"Same token reuses reservation")
            reject(lambda:reserve(1,"Changed reflection.","one"),journals.JournalStateError,"Retry token cannot change submitted answer")
            reject(lambda:reserve(2,"Another message.","parallel"),journals.JournalStateError,"Parallel pending reply rejected")
            claimed=chat.claim_turn(conn,o1,p1,e1,job1["id"])
            check(claimed["job"]["state"]=="running" and claimed["messages"][-1]["content"]=="My reflection.","Claim starts with original current transcript before optional context retrieval")
            check(chat.claim_turn(conn,o1,p1,e1,job1["id"])["messages"] is None,"Running reservation cannot dispatch twice")
            check(chat.finish_turn(conn,o1,p1,e1,job1["id"],"What changed for you?")["state"]=="completed","Generated response saved once")
            check(chat.finish_turn(conn,o1,p1,e1,job1["id"],"Duplicate response")["state"]=="completed","Duplicate completion cannot overwrite reply")
            check(len(journals.read_conversation(conn,o1,p1,e1)["turns"])==3,"Exactly one human turn and one generated reply")
            reject(lambda:reserve(1,"Stale answer","stale"),journals.JournalStateError,"Stale conversation sequence rejected")

            job2=reserve(3,"Second reflection.","two")
            cur.execute("UPDATE journal_entries SET ai_preference='private' WHERE id=%s",(e1,))
            cancelled=chat.claim_turn(conn,o1,p1,e1,job2["id"])
            check(cancelled["job"]["state"]=="cancelled" and cancelled["messages"] is None,"Consent changed before dispatch cancels request")
            check(chat.credit_status(conn,o1)["remaining_turns"]==4,"Unstarted cancellation releases reserved credit")
            cur.execute("UPDATE journal_entries SET ai_preference='inherit' WHERE id=%s",(e1,))
            retry=reserve(4,"Second reflection.","two-retry",True)
            check(retry["answer_sequence"]==job2["answer_sequence"],"Explicit retry preserves original human turn")
            chat.claim_turn(conn,o1,p1,e1,retry["id"])
            reject(lambda:chat.cancel_reserved_turn(conn,o1,p1,e1,retry["id"]),journals.JournalStateError,"Started attempt cannot be auto-refunded")
            cur.execute("UPDATE profiles SET profile_data=%s WHERE id=%s",(Jsonb({"consent":{"has_consent":True,"allow_remote_processing":False}}),p1))
            check(chat.finish_turn(conn,o1,p1,e1,retry["id"],"Should not be delivered")["state"]=="discarded","Revoked consent suppresses completed reply")
            check(len(journals.read_conversation(conn,o1,p1,e1)["turns"])==4,"Revoked reply was not inserted")
            cur.execute("UPDATE profiles SET profile_data=%s WHERE id=%s",(consent,p1))
            failed=reserve(4,"Second reflection.","two-retry-2",True)
            chat.claim_turn(conn,o1,p1,e1,failed["id"])
            check(chat.finish_turn(conn,o1,p1,e1,failed["id"],None)["state"]=="failed","Failed provider response recorded without automatic retry")
            check(chat.claim_turn(conn,o1,p1,e1,failed["id"])["messages"] is None,"Failed job cannot call provider again")
            check(chat.credit_status(conn,o1)["used_turns"]==3,"Only started attempts consume credits after cancellation")
            again=reserve(4,"Second reflection.","two-retry-3",True)
            check(chat.cancel_reserved_turn(conn,o1,p1,e1,again["id"])["state"]=="cancelled","Explicit unstarted cancellation allowed")
            check(chat.cancel_reserved_turn(conn,o1,p1,e1,again["id"])["state"]=="cancelled","Repeated cancellation does not refund twice")
            check(chat.credit_status(conn,o1)["used_turns"]==3,"Credit ledger remains consistent")
            check(journals.human_journal_text(conn,o1,p1,e1)=="My reflection.\n\nSecond reflection.","Only distinct human responses eligible for future journal publication")
            chat.start_conversational(conn,o2,p2,e2)
            check(chat.credit_status(conn,o2)["remaining_turns"]==0,"Other account receives no credit")
            reject(lambda:chat.reserve_turn(conn,o2,p2,e2,1,"My other reflection.","other",confirmed=True),chat.CreditsUnavailable,"Another account cannot spend owner's credits")
            cur.execute("SELECT content,status,allow_ai_processing,document_id FROM journal_entries WHERE id=%s",(e1,))
            check(cur.fetchone()==("","draft",False,None),"Original journal publication and model data untouched")
            cur.execute("DELETE FROM journals WHERE id=%s",(j1,))
            cur.execute("SELECT entry_id,state FROM philosopher_paid_turns WHERE id=%s",(job1["id"],))
            check(cur.fetchone()==(None,"completed"),"Deleting journal removes transcript but retains non-content accounting record")
            check(len(journals.read_conversation(conn,o2,p2,e2)["turns"])==1,"Other account transcript retained")
        conn.rollback()
        with conn.cursor() as cur:
            check(counts(cur)==before,"Protected existing table counts restored")
            cur.execute("SELECT COUNT(*) FROM philosopher_turn_credits WHERE user_id IN (%s,%s)",(o1,o2))
            check(cur.fetchone()[0]==0,"Fixture credits rolled back")
            cur.execute("SELECT COUNT(*) FROM philosopher_paid_turns WHERE user_id IN (%s,%s)",(o1,o2))
            check(cur.fetchone()[0]==0,"Fixture accounting records rolled back")
        conn.rollback()
        print(f"Paid philosopher verification: {passed} checks passed.")
        print("All fixtures rolled back. No actual provider requests or account credit allocations.")
    finally:
        conn.rollback()
        conn.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--migrate-local",action="store_true")
    group.add_argument("--verify-local",action="store_true")
    args=parser.parse_args()
    guard()
    migrate() if args.migrate_local else verify()
