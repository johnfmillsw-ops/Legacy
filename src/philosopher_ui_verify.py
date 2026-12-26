"""Rollback-only portrait/title endpoint checks, using existing local fixture guard."""
import ast
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import os
import secrets
from unittest.mock import patch
from flask import Flask, abort, request, session
from flask_login import LoginManager, UserMixin
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from philosopher_journals_local import guard, target_conn, counts, local_dsn, config_path, TARGET
from philosopher_ui_local import limits, require_column

def verify():
    guard()
    os.environ.update(DATABASE_URL=local_dsn(config_path(),{TARGET},TARGET),
                      LEGACY_PHILOSOPHER_JOURNALS_ENABLED="true",
                      LEGACY_PHILOSOPHER_PAID_ENABLED="false",
                      LEGACY_PERSONALITY_ENABLED="false",XAI_API_KEY="")
    conn=target_conn()
    passed=0
    def check(ok,label):
        nonlocal passed
        assert ok,label
        passed+=1
        print("PASS:",label)
    @contextmanager
    def fixture_connection():
        previous=conn.row_factory
        conn.row_factory=dict_row
        try:
            with conn.transaction():yield conn
        finally:conn.row_factory=previous
    try:
        with conn.cursor() as cur:
            limits(cur);require_column(cur)
            before=counts(cur)
            o1,p1,o2,p2=[uuid4().hex for _ in range(4)]
            for user,profile,name in [(o1,p1,"John Test"),(o2,p2,"Other Account")]:
                cur.execute("INSERT INTO users (id,email,password_hash,created_utc) VALUES (%s,%s,'ROLLBACK_FIXTURE',NOW())",(user,user+"@example.invalid"))
                cur.execute("""INSERT INTO profiles (id,owner_id,display_name,created_utc,profile_data)
                               VALUES (%s,%s,%s,NOW(),%s)""",(profile,user,name,Jsonb({"consent":{"has_consent":True,"allow_remote_processing":True}})))
            figure="test-"+uuid4().hex
            cur.execute("""INSERT INTO philosopher_catalog
                           (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                           VALUES (%s,'Miyamoto Musashi',1645,'rollback test','approved',NOW(),'rollback test','Reflective pilot')""",(figure,))
        import database
        import philosopher_journal_routes as api
        import philosopher_catalog as cat
        import journal_db
        with patch.object(database,"database_connection",fixture_connection),patch.object(journal_db,"database_connection",fixture_connection),patch.object(api,"database_connection",fixture_connection):
            image=(Path(__file__).resolve().parent/"philosopher_seed/musashi.webp").read_bytes()
            qlease=cat.claim_asset(conn,figure,"questions","en")["lease_token"]
            cat.finish_questions(conn,figure,"en",qlease,["What matters most today?"])
            cat.review_asset(conn,figure,"questions","en",True,"rollback test")
            lease=cat.claim_asset(conn,figure,"portrait","und")["lease_token"]
            cat.finish_portrait(conn,figure,lease,"philosophers/"+figure+"/pilot.webp","image/webp",sha256(image).hexdigest(),len(image))
            with conn.cursor() as cur:
                cur.execute("UPDATE philosopher_assets SET portrait_data=%s WHERE philosopher_id=%s AND kind='portrait'",(image,figure))
            app=Flask("philosopher-ui-local");app.config.update(TESTING=True,SECRET_KEY="rollback-only")
            manager=LoginManager(app)
            class User(UserMixin):
                def __init__(self,uid):self.id=uid
            @manager.user_loader
            def load(uid):return User(uid) if uid in (o1,o2) else None
            app.register_blueprint(api.philosopher_journal_bp)
            tree=ast.parse(Path(__file__).with_name("webapp.py").read_text())
            guard_node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="protect_post_requests")
            exec(compile(ast.Module(body=[guard_node],type_ignores=[]),"<csrf>","exec"),
                 {"app":app,"request":request,"session":session,"secrets":secrets,"abort":abort})
            def client(owner,profile):
                c=app.test_client()
                with c.session_transaction() as sess:
                    sess.update(_user_id=owner,_fresh=True,profile_id=profile,_csrf_token=owner)
                return c
            a,b=client(o1,p1),client(o2,p2)
            root="/api/philosopher-journals"
            portrait=root+"/portraits/"+figure
            check(app.test_client().get(portrait).status_code in (302,401),"Anonymous cannot retrieve portrait")
            check(a.get(portrait).status_code==404,"Unreviewed portrait hidden")
            cat.review_asset(conn,figure,"portrait","und",True,"rollback test")
            resp=a.get(portrait)
            check(resp.status_code==200 and resp.data==image and resp.mimetype=="image/webp","Stored image bytes returned")
            check(b.get(portrait).data==image,"Accounts reuse identical portrait bytes")
            check(a.get(root+"/portraits/nonexistent").status_code==404,"Missing portrait gives fallback status")
            def post(c,owner,path,**fields):return c.post(path,data={**fields,"_csrf_token":owner})
            fields={"philosopher_id":figure,"mode":"guided","language":"en","request_token":"test-journal"}
            created=post(a,o1,root+"/books",**fields)
            check(created.status_code==201,"Create real philosopher book")
            book=created.get_json()["book"]
            jid=book["id"]
            check(book["title"]=="John and Musashi","Default title is account first name and philosopher")
            check(post(a,o1,root+"/books",**fields).get_json()["book"]["id"]==jid,"Creation retry unchanged")
            custom=post(a,o1,root+"/books",**{**fields,"request_token":"custom","title":"My own title"})
            check(custom.get_json()["book"]["title"]=="My own title","Custom creation title respected")
            route=root+"/books/"+jid+"/rename"
            check(a.post(route,data={"title":"No token"}).status_code==403,"Rename requires existing CSRF")
            check(post(b,o2,route,title="Stolen").status_code==403,"Outsider cannot rename")
            check(post(a,o1,route,title=" ").status_code==400,"Blank name denied")
            updated=post(a,o1,route,title="Lessons from Musashi")
            check(updated.status_code==200 and updated.get_json()["book"]["title"]=="Lessons from Musashi","Owner may rename")
            check(updated.get_json()["book"]["philosopher_id"]==figure,"Renaming preserves philosopher")
            check(a.get(portrait).data==image,"Renaming preserves portrait")
            listed=a.get(root+"/books").get_json()["books"]
            check(any(book["title"]=="Lessons from Musashi" and book["portrait_ready"] for book in listed),"Shelf returns persisted name and portrait")
            check(b.get(root+"/books").get_json()["books"]==[],"Other owner's books hidden")
            cat.review_asset(conn,figure,"portrait","und",False,"rollback test")
            check(a.get(portrait).status_code==404,"Rejected image no longer served")
            check(not next(book for book in a.get(root+"/books").get_json()["books"] if book["id"]==jid)["portrait_ready"],"Rejected portrait removed from shelf metadata")
        conn.rollback()
        with conn.cursor() as cur:
            check(counts(cur)==before,"Protected account and model data unchanged")
        print(f"Philosopher UI endpoint verification: {passed} checks passed. Fixtures rolled back.")
    finally:
        conn.rollback();conn.close()
if __name__=="__main__":verify()
