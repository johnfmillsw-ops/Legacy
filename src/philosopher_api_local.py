"""Rollback-only HTTP integration tests against legacy_philosophers.

Uses the unchanged existing journal blueprint and save function, with indexing
intercepted. Does not import webapp or start any workers or provider requests.
"""
import ast
from contextlib import contextmanager
from pathlib import Path
import os
import secrets
from unittest.mock import patch, Mock
from uuid import uuid4

from flask import Flask, abort, request, session
from flask_login import LoginManager, UserMixin
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from philosopher_journals_local import (
    guard, target_conn, counts, existing_tables, TABLES, stop,
    local_dsn, config_path, TARGET,
)


def verify():
    guard()
    # Explicitly bind legacy database import to the verified local DB, even
    # if the user's shell had an unrelated DATABASE_URL exported.
    os.environ["DATABASE_URL"] = local_dsn(config_path(), {TARGET}, TARGET)
    os.environ["LEGACY_PERSONALITY_ENABLED"] = "false"
    os.environ["LEGACY_PHILOSOPHER_JOURNALS_ENABLED"] = "true"
    os.environ["LEGACY_PHILOSOPHER_PAID_ENABLED"] = "false"
    os.environ["XAI_API_KEY"] = ""
    conn = target_conn()
    passed = 0
    def check(ok, label):
        nonlocal passed
        if not ok:
            raise AssertionError(label)
        passed += 1
        print("PASS:", label)

    @contextmanager
    def fixture_connection():
        # Every request writes only to the same uncommitted fixture DB
        # transaction. Match the original production row factory.
        original = conn.row_factory
        conn.row_factory = dict_row
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.row_factory = original

    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public,pg_catalog")
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='30s'")
            if existing_tables(cur) != set(TABLES):
                stop("Philosopher foundation missing.")
            for table in ("philosopher_paid_turns","philosopher_turn_credits"):
                cur.execute("SELECT to_regclass(%s)",("public."+table,))
                if cur.fetchone()[0] is None:
                    stop("Paid pilot migration missing.")
            before = counts(cur)
            o1,p1,o2,p2 = [uuid4().hex for _ in range(4)]
            for owner,profile in ((o1,p1),(o2,p2)):
                cur.execute(
                    "INSERT INTO users (id,email,password_hash,created_utc) VALUES (%s,%s,'ROLLBACK_FIXTURE',NOW())",
                    (owner,owner+"@example.invalid"),
                )
                cur.execute(
                    """INSERT INTO profiles (id,owner_id,display_name,created_utc,profile_data)
                       VALUES (%s,%s,'Rollback fixture',NOW(),%s)""",
                    (profile,owner,Jsonb({"consent":{"has_consent":True,"allow_remote_processing":True}})),
                )
            figure="test-"+uuid4().hex
            pending="test-"+uuid4().hex
            cur.execute(
                """INSERT INTO philosopher_catalog
                   (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                   VALUES (%s,'Fixture philosopher',1645,'Test only','approved',NOW(),'rollback test','Reflection and virtue.')""",
                (figure,),
            )
            cur.execute("INSERT INTO philosopher_catalog (id,display_name) VALUES (%s,'Pending fixture')",(pending,))

        import database
        import philosopher_catalog as catalog_service
        with patch.object(database,"database_connection",fixture_connection):
            # Import only the tested blueprints, never webapp (which starts background services).
            import journal_db
            import journal_routes
            import philosopher_journal_routes as api
            from philosopher_journal_routes import philosopher_journal_bp
            with patch.object(journal_db,"database_connection",fixture_connection), \
                 patch.object(api,"database_connection",fixture_connection), \
                 patch.object(journal_routes,"index_journal_entry",Mock(return_value={})) as index_spy:
                lease=catalog_service.claim_asset(conn,figure,"questions","en")["lease_token"]
                catalog_service.finish_questions(conn,figure,"en",lease,["What matters most?","What can you change?","What matters today?","How do you listen?","What guides your choices?","What deserves your effort?"])
                catalog_service.review_asset(conn,figure,"questions","en",True,"rollback test")

                from hashlib import sha256
                image=(Path(__file__).parent/"philosopher_seed/nietzsche.webp").read_bytes()
                lease=catalog_service.claim_asset(conn,figure,"portrait","und")["lease_token"]
                catalog_service.finish_portrait(conn,figure,lease,"philosophers/"+figure+"/test.webp",
                                                "image/webp",sha256(image).hexdigest(),len(image))
                conn.execute("UPDATE philosopher_assets SET portrait_data=%s WHERE philosopher_id=%s AND kind='portrait'",
                             (image,figure))
                catalog_service.review_asset(conn,figure,"portrait","und",True,"rollback test")

                app=Flask("philosopher-api-test")
                app.config.update(TESTING=True,SECRET_KEY="local-rollback-fixture")
                manager=LoginManager(app)
                class FixtureUser(UserMixin):
                    def __init__(self,owner):
                        self.id=owner
                @manager.user_loader
                def load_user(owner):
                    return FixtureUser(owner) if owner in (o1,o2) else None
                app.register_blueprint(journal_routes.journal_bp)
                app.register_blueprint(philosopher_journal_bp)

                # Install the exact existing global POST CSRF function without
                # importing the rest of webapp or executing any of its startup.
                tree=ast.parse(Path(__file__).with_name("webapp.py").read_text(encoding="utf-8"))
                node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="protect_post_requests")
                exec(compile(ast.Module(body=[node],type_ignores=[]),"<existing CSRF guard>","exec"),
                     {"app":app,"request":request,"session":session,"secrets":secrets,"abort":abort})

                root="/api/philosopher-journals"
                def signed_client(owner, profile):
                    client=app.test_client()
                    with client.session_transaction() as sess:
                        sess["_user_id"]=owner
                        sess["_fresh"]=True
                        sess["profile_id"]=profile
                        sess["_csrf_token"]="fixture-token-"+owner
                    return client
                a=signed_client(o1,p1)
                b=signed_client(o2,p2)
                def post(client, owner, path, **data):
                    return client.post(path,data={**data,"_csrf_token":"fixture-token-"+owner})
                def payload(resp,status,label):
                    check(resp.status_code==status,label+" ("+str(resp.status_code)+")")
                    if status in (200,201):
                        check(resp.get_json()["success"] is True,label+" response")
                    return resp.get_json()
                check(app.test_client().get(root+"/catalog").status_code in (302,401),"Anonymous catalog denied")
                with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_JOURNALS_ENABLED":"false"}):
                    check(a.get(root+"/catalog").status_code==404,"Feature disabled by default gate")
                for endpoint in ("/resolve","/prepare"):
                    check(post(a,o1,root+endpoint,name="Unknown",confirmed="true").status_code==404,
                          "No public catalog writes through "+endpoint)
                info=payload(a.get(root+"/catalog"),200,"Authenticated catalog")
                check(any(f["id"]==figure and f["guided_ready"] for f in info["figures"]),"Reviewed bank visible")
                check(all(f["id"]!=pending for f in info["figures"]),"Pending figure hidden")
                check("no-store" in a.get(root+"/catalog").headers["Cache-Control"],"API responses are non-cacheable")
                check(a.post(root+"/books",data={"philosopher_id":figure}).status_code==403,"Original CSRF guard rejects missing token")

                def book(client,owner,token,mode="guided",title="Fixture book"):
                    return post(client,owner,root+"/books",philosopher_id=figure,language="en",mode=mode,title=title,request_token=token)
                new=payload(book(a,o1,"book-one"),201,"Create philosopher book")
                first=new["book"]
                jid=first["id"]
                for mode in ("guided","conversational"):
                    check(new["openings"][mode]["content"]=="What matters most?","Create returns the reviewed "+mode+" question")
                retry=payload(book(a,o1,"book-one"),200,"Idempotent book creation")
                check(retry["book"]["id"]==jid and not retry["openings"],"A repeated create request resumes current history")
                reopened=payload(a.get(root+"/books/"+jid+"/thread?opening=1"),200,"Reopen empty journal")
                check(reopened["openings"]==new["openings"] and reopened["conversation"] is None,
                      "Opening preview is stable and does not create a draft")
                check(book(a,o1,"book-one",title="Changed book").status_code==409,"Token cannot create a different book")
                check(b.get(root+"/books/"+jid).status_code==403,"Outsider cannot open book")
                check(payload(b.get(root+"/books"),200,"Other account library")["books"]==[],"Other user does not see book")
                check(post(b,o2,root+"/books/"+jid+"/entries",request_token="steal").status_code==403,"Outsider cannot create entry")
                def new_entry(client,owner,journal,token):
                    return post(client,owner,root+"/books/"+journal+"/entries",request_token=token)
                opened=payload(new_entry(a,o1,jid,"entry-one"),201,"Create guided entry")["conversation"]
                eid=opened["session"]["entry_id"]
                check(opened["turns"][0]["content"]=="What matters most?","Stored question delivered")
                check(payload(new_entry(a,o1,jid,"entry-one"),200,"Entry creation retry")["conversation"]==opened,"Same token no duplicate entry")
                check(b.get(root+"/entries/"+eid).status_code==403,"Outsider transcript denied")
                check(b.get(root+"/entries/"+eid+"/journal-preview").status_code==403,"Outsider human-text preview denied")
                check(post(b,o2,root+"/entries/"+eid+"/finish").status_code==403,"Outsider finish denied")
                check(post(a,o1,root+"/entries/"+eid+"/finish").status_code==409,"Empty reflection cannot be finished")
                answer=payload(post(a,o1,root+"/entries/"+eid+"/answer",sequence="1",text="My own words.",request_token="a1"),200,"Save guided response")["conversation"]
                check([t["role"] for t in answer["turns"]]==["guide","user","guide"],"Human answer followed by curated question")
                check(payload(a.get(root+"/entries/"+eid+"/journal-preview"),200,"Human-only preview")["content"]=="My own words.","Guide questions excluded")
                check(post(a,o1,root+"/entries/"+eid+"/answer",sequence="1",text="Late answer",request_token="late").status_code==409,"Stale answer rejected")
                handoff=payload(post(a,o1,root+"/entries/"+eid+"/finish"),200,"Seal and prepare original save")
                check(handoff["content"]=="My own words." and handoff["save_url"]=="/api/journals/entries/"+eid+"/save","Only human text forwarded to actual original save route")
                check(index_spy.call_count==0,"Finish alone makes no learning or indexing call")
                check(post(a,o1,root+"/entries/"+eid+"/answer",sequence="3",text="Changed",request_token="after").status_code==409,"Sealed transcript cannot append")
                check(payload(post(a,o1,root+"/entries/"+eid+"/finish"),200,"Repeat finish")["content"]==handoff["content"],"Handoff retry identical")
                original=payload(post(a,o1,handoff["save_url"],title="My journal",content=handoff["content"],publish="true"),200,"Original journal publish route")["entry"]
                check(original["status"]=="published" and original["content"]=="My own words.","Existing save function publishes human text")
                check(original["allow_ai_processing"] is True and index_spy.call_count==1,"Original authorized indexing hook reached once (mocked)")
                check(payload(post(a,o1,root+"/entries/"+eid+"/finish"),200,"Finished journal retry")["already_published"] is True,"Already published handoff does not index again")

                # The ordinary route and privacy semantics are unchanged.
                private_book=payload(book(a,o1,"book-private"),201,"Private journal fixture")["book"]["id"]
                private_entry=payload(new_entry(a,o1,private_book,"entry-private"),201,"Private entry fixture")["conversation"]["session"]["entry_id"]
                post(a,o1,root+"/entries/"+private_entry+"/answer",sequence="1",text="Private human text.",request_token="p1")
                with conn.cursor() as cur:
                    cur.execute("UPDATE journal_entries SET ai_preference='private' WHERE id=%s",(private_entry,))
                p_handoff=payload(post(a,o1,root+"/entries/"+private_entry+"/finish"),200,"Finish private journal")
                p_saved=payload(post(a,o1,p_handoff["save_url"],title="Private",content=p_handoff["content"],publish="true"),200,"Original private publish")["entry"]
                check(p_saved["allow_ai_processing"] is False and index_spy.call_count==1,"Private entry never triggers indexing")
                old=payload(post(a,o1,"/api/journals",title="Ordinary fixture"),201,"Original ordinary journal creation")["journal"]["id"]
                old_entry=payload(post(a,o1,"/api/journals/"+old+"/entries"),201,"Original ordinary entry creation")["entry"]["id"]
                old_saved=payload(post(a,o1,"/api/journals/entries/"+old_entry+"/save",title="Ordinary",content="Ordinary human text.",publish="true"),200,"Original ordinary publish")["entry"]
                check(old_saved["content"]=="Ordinary human text." and index_spy.call_count==2,"Ordinary journal publication behavior unchanged")

                paid_jid=payload(book(a,o1,"paid-book","conversational"),201,"Conversational book creation")["book"]["id"]
                paid_eid=payload(new_entry(a,o1,paid_jid,"paid-entry"),201,"Free conversational opener")["conversation"]["session"]["entry_id"]
                check(payload(a.get(root+"/credits"),200,"Owner credit status")["credits"]["remaining_turns"]==0,"No credits automatically allocated")
                check(post(a,o1,root+"/entries/"+paid_eid+"/reply",sequence="1",text="Test reply",request_token="c1",confirmed="true").status_code==403,"Disabled paid reply makes no request")
                check(len(payload(a.get(root+"/entries/"+paid_eid),200,"Read conversation")["conversation"]["turns"])==1,"Disabled paid request adds no response")
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM philosopher_paid_turns WHERE user_id=%s",(o1,))
                    check(cur.fetchone()[0]==0,"No paid attempts created during integration test")
                check(index_spy.call_count==2,"Only original authorized publish operations reached mocked indexing")
                # Continuous thread and mixed-mode extension (all rows are fixtures).
                import philosopher_conversation as chat_service
                import philosopher_thread as thread_service
                calls=[]
                def fake_dispatch(_factory,owner,profile,entry,seq,text,token,*,confirmed=False,retry_failed=False):
                    reserved=chat_service.reserve_turn(conn,owner,profile,entry,seq,text,token,confirmed=confirmed,retry_failed=retry_failed)
                    if reserved["state"]!="reserved":
                        return reserved
                    claim=chat_service.claim_turn(conn,owner,profile,entry,reserved["id"])
                    if claim["messages"] is None:
                        return claim["job"]
                    calls.append(claim["messages"])
                    return chat_service.finish_turn(conn,owner,profile,entry,reserved["id"],"A fixture philosophical reply?")
                with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_PAID_ENABLED":"true"}),patch.object(api,"send_paid_turn",side_effect=fake_dispatch):
                    mixed=payload(book(a,o1,"mixed-book"),201,"Create mixed-mode book")["book"]["id"]
                    thread=root+"/books/"+mixed+"/thread"
                    check(payload(a.get(thread),200,"Empty thread")["conversation"] is None,"Opening an empty book does not create an entry")
                    check(b.get(thread).status_code==403,"Outsider cannot read unified thread")
                    begin=root+"/books/"+mixed+"/entries"
                    x=payload(post(a,o1,begin,thread="true",mode="guided",request_token="mixed-first"),201,"Start thread")["conversation"]
                    mid=x["session"]["entry_id"]
                    ep=root+"/entries/"+mid
                    check(payload(post(a,o1,begin,thread="true",mode="guided",request_token="another-tab"),200,"Resume same thread")["conversation"]["session"]["entry_id"]==mid,"No parallel draft from another tab")
                    check(post(b,o2,ep+"/mode",mode="conversational",sequence="1").status_code==403,"Outsider cannot switch mode")
                    with conn.cursor() as cur:
                        cur.execute("""INSERT INTO philosopher_turn_credits (user_id,month_utc,allocated_turns)
                            VALUES (%s,date_trunc('month',NOW() AT TIME ZONE 'UTC')::date,5)""",(o1,))
                    first_answer=payload(post(a,o1,ep+"/answer",sequence="1",text="My guided reflection.",request_token="mixed-a"),200,"Guided answer")["conversation"]
                    switched=payload(post(a,o1,ep+"/mode",mode="conversational",sequence="3"),200,"Switch to conversational")["conversation"]
                    check(switched["session"]["entry_id"]==mid and switched["turns"]==first_answer["turns"],"Mode switch retains exact original turns")
                    check(chat_service.credit_status(conn,o1)["remaining_turns"]==5 and not calls,"Switch and guided answer cost no credits")
                    check(post(a,o1,ep+"/mode",mode="guided",sequence="1").status_code==409,"Stale mode switch rejected")
                    with conn.transaction(force_rollback=True):
                        chat_service.reserve_turn(conn,o1,p1,mid,3,"Pending fixture","mixed-pending",confirmed=True)
                        check(post(a,o1,ep+"/mode",mode="guided",sequence="4").status_code==409,"Mode cannot change during a pending paid reply")
                    check(chat_service.credit_status(conn,o1)["remaining_turns"]==5,"Pending fixture rolled back without credit cost")
                    paid=payload(post(a,o1,ep+"/reply",sequence="3",text="My paid reflection.",request_token="mixed-b",confirmed="true"),200,"Mocked paid response")
                    check(paid["conversation"]["turns"][-1]["source"]=="generated" and len(calls)==1,"One generated reply for one credit")
                    check(chat_service.credit_status(conn,o1)["remaining_turns"]==4,"Exactly one credit spent")
                    switch_back=payload(post(a,o1,ep+"/mode",mode="guided",sequence="5"),200,"Switch back to free")["conversation"]
                    check(switch_back["turns"][-1]["source"]=="curated" and len(calls)==1,"Switching back supplies stored question without paid call")
                    answered=payload(post(a,o1,ep+"/answer",sequence="6",text="My second guided reflection.",request_token="mixed-c"),200,"Continue guided")["conversation"]
                    check([t["mode"] for t in answered["turns"] if t["role"]=="user"]==["guided","conversational","guided"],"Each answer keeps its original mode")
                    checked=payload(post(a,o1,ep+"/finish"),200,"Finish mixed reflection")
                    check(checked["content"]=="My guided reflection.\n\nMy paid reflection.\n\nMy second guided reflection.","Only new human answers handed off together")
                    payload(post(a,o1,checked["save_url"],title="Mixed reflection",content=checked["content"],publish="true"),200,"Save through original publisher")
                    with conn.cursor() as cur:
                        cur.execute("UPDATE journal_philosophy_conversations SET created_utc=NOW()-INTERVAL '1 day' WHERE entry_id=%s",(mid,))
                    saved=payload(a.get(thread),200,"Reopen saved chat")
                    check(saved["entry_status"]=="published" and saved["conversation"]["turns"]==answered["turns"],"All mixed turns preserved after publication")
                    next_entry=payload(post(a,o1,begin,thread="true",mode="conversational",request_token="mixed-next"),201,"Continue same book")["conversation"]
                    nid=next_entry["session"]["entry_id"]
                    check(nid!=mid and next_entry["turns"]==[],"Paid continuation starts without unrelated opener")
                    whole=payload(a.get(thread),200,"Unified history after saving")
                    check([t["content"] for t in whole["history"]["turns"]]==[t["content"] for t in answered["turns"]],"Earlier checkpoint remains in one scrollable history")
                    with patch.object(thread_service,"PAGE",3):
                        page=payload(a.get(thread),200,"Bounded history")["history"]
                        check(len(page["turns"])==3 and page["before"] is not None,"Older messages use bounded pagination")
                        cursor=page["before"]
                        params={"focus":nid,"before_entry":cursor["entry_id"],"before_sequence":cursor["sequence"]}
                        earlier=payload(a.get(thread,query_string=params),200,"Earlier history page")["history"]
                        check(not set(t["sequence"] for t in page["turns"]) & set(t["sequence"] for t in earlier["turns"]),"History pages do not duplicate turns")
                    nep=root+"/entries/"+nid
                    payload(post(a,o1,nep+"/reply",sequence="0",text="Continue that thought.",request_token="mixed-d",confirmed="true"),200,"Continue paid dialogue")
                    check(len(calls)==2 and any(m["content"]=="My guided reflection." for m in calls[-1]),"Same bounded AI call sees preceding authorized checkpoint")
                    with conn.cursor() as cur:
                        cur.execute("UPDATE journal_entries SET ai_preference='private',allow_ai_processing=FALSE WHERE id=%s",(mid,))
                    payload(post(a,o1,nep+"/reply",sequence="2",text="Another thought.",request_token="mixed-e",confirmed="true"),200,"Continue after older privacy change")
                    check(len(calls)==3 and not any(m["content"]=="My guided reflection." for m in calls[-1]),"Private earlier checkpoint excluded from paid context")
                    check(chat_service.credit_status(conn,o1)["remaining_turns"]==2,"Only three mocked replies spend credits")

        conn.rollback()
        with conn.cursor() as cur:
            check(counts(cur)==before,"Existing table counts restored after fixture rollback")
            cur.execute("SELECT COUNT(*) FROM philosopher_catalog WHERE id IN (%s,%s)",(figure,pending))
            check(cur.fetchone()[0]==0,"Test catalogs rolled back")
        conn.rollback()
        print(f"Philosopher API: {passed} checks passed.")
        print("All fixtures rolled back. No actual AI, indexing, worker or production operations.")
    finally:
        conn.rollback()
        conn.close()


if __name__=="__main__":
    verify()
