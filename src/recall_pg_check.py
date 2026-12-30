"""Smoke-test actual PostgreSQL retrieval with fabricated records, then rollback.

No Flask startup, background workers, paid calls, live users or real journal text.
"""
import ast
import json
from pathlib import Path
import sys
import types
from contextlib import contextmanager
from uuid import uuid4
from unittest.mock import patch


def require(condition,label):
    if not condition:
        raise RuntimeError(label)


def select_query(src,filename,marker):
    tree=ast.parse((src/filename).read_text())
    queries=[n.value for n in ast.walk(tree) if isinstance(n,ast.Constant)
             and isinstance(n.value,str) and marker in n.value and "SELECT" in n.value]
    require(len(queries)==1,filename+" SQL selection")
    return queries[0]


def check(conn,src):
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from recall_store import load, read, change, public
    from recall_trial import verify_local
    require(conn.info.dbname.startswith("legacy30_test_"),"Dedicated test database required")
    verify_local(conn,conn.info.dbname)
    conn.commit()
    ids=[uuid4().hex for i in range(8)]
    u,p,j,e,d,c,m,second=ids
    text="Zinnia compass at the lakeside. A journal test."
    vector=json.dumps([1.0]+[0.0]*383)
    guidance_sql=select_query(src,"guidance.py","AND NOT (m.id=ANY")
    phil_sql=select_query(src,"philosopher_conversation.py","FROM legacy30_memories m")
    passages=select_query(src,"retrieval.py","WITH authorized AS")
    privacy=select_query(src,"journal_privacy.py","WHERE e.id = ANY")
    # The actual app's learning-eligibility function runs with the rollback
    # connection. Its unrelated service/provider imports are excluded here.
    mod=types.ModuleType("database")
    @contextmanager
    def use_connection():
        yield conn
    mod.database_connection=use_connection
    with patch.dict(sys.modules,{"database":mod}):
        import journal_privacy
    with conn.transaction(force_rollback=True),conn.cursor(row_factory=dict_row) as cur:
        def query(q,*args):
            cur.execute(q,args)
            return cur.fetchone()
        cur.execute("INSERT INTO users(id,email,password_hash,created_utc) VALUES(%s,%s,%s,now())",
                    (u,u+"@example.invalid","never-used"))
        cur.execute("""INSERT INTO profiles(id,owner_id,display_name,created_utc,updated_utc,profile_data)
                    VALUES(%s,%s,'Synthetic',now(),now(),%s)""",(p,u,Jsonb({"consent":{
                        "has_consent":True,"allow_remote_processing":True}})))
        cur.execute("""INSERT INTO journals(id,profile_id,title,subtitle,design,ai_default_enabled)
                    VALUES(%s,%s,'Test journal','',%s,TRUE)""",(j,p,Jsonb({})))
        cur.execute("""INSERT INTO knowledge_documents(id,profile_id,title,source_type,original_text,metadata)
                    VALUES(%s,%s,'Test document','text',%s,%s)""",
                    (d,p,text,Jsonb(dict(origin="written_journal",journal_entry_id=e,journal_id=j))))
        cur.execute("""INSERT INTO journal_entries(id,journal_id) VALUES(%s,%s)""",(e,j))
        cur.execute("""UPDATE journal_entries SET title='Synthetic',content=%s,status='published',
                allow_ai_processing=TRUE,published_utc=now(),document_id=%s WHERE id=%s""",(text,d,e))
        cur.execute("""INSERT INTO knowledge_chunks(id,document_id,chunk_index,chunk_text,token_start,token_end)
                    VALUES(%s,%s,0,%s,0,8)""",(c,d,text))
        cur.execute("""INSERT INTO structured_memories(id,profile_id,source_document_id,source_chunk_id,
                    category,memory_text,source_excerpt,status,reviewed_utc)
                    VALUES(%s,%s,%s,%s,'reflection',%s,%s,'approved',now())""",(m,p,d,c,text,text))
        for table,view,field,key in [
            ("journal_entries","legacy30_entries","content",e),
            ("knowledge_documents","legacy30_documents","original_text",d),
            ("knowledge_chunks","legacy30_chunks","chunk_text",c),
            ("structured_memories","legacy30_memories","memory_text",m)]:
            stored=query(f"SELECT {field},l30_{field} AS sealed FROM {table} WHERE id=%s",key)
            require(stored[field]=="[sealed]" and stored["sealed"],"encrypted field "+table)
            require(query(f"SELECT {field} FROM {view} WHERE id=%s",key)[field]==text,"view "+table)
        try:
            read(cur,u+"other",p)
        except PermissionError:
            pass
        else:
            raise RuntimeError("Non-owner access")
        def mask():
            return load(cur,u,p)
        require(not mask(),"default allow")
        change(cur,u,p,"topic","zinnia",True)
        require(m in mask().memories,"topic closure")
        cur.execute("INSERT INTO journal_entries(id,journal_id,title) VALUES(%s,%s,'Zinnia in winter')",(second,j))
        require(second in mask().entries,"future entry")
        change(cur,u,p,"entry",e,True)
        change(cur,u,p,"topic","zinnia",False)
        require(mask().entries=={e},"manual retained")
        change(cur,u,p,"journal",j,True)
        change(cur,u,p,"entry",e,False)
        require(mask().entries=={e,second},"journal wins")
        change(cur,u,p,"journal",j,False)
        http_check(conn,src,u,p,e,j)
        cur.execute("UPDATE knowledge_chunks SET embedding=%s::vector,embedding_model=%s WHERE id=%s",
                    (vector,"sentence-transformers/all-MiniLM-L6-v2",c))
        def recall_expected(allowed):
            state=mask()
            mid,docs=list(state.memories),list(state.documents)
            require(bool(query(guidance_sql,p,u,mid,docs))==allowed,"Guidance filtering")
            require(bool(query(phil_sql+" AND NOT (m.id=ANY(%s::text[])) AND NOT (d.id=ANY(%s::text[]))",
                          p,u,mid,docs))==allowed,"philosopher filtering")
            require(bool(query(passages,p,u,docs,vector,vector,vector,20,"zinnia","zinnia","zinnia",20,60,60,5))==allowed,
                    "passage filtering")
            row=query(privacy+" FOR UPDATE OF j, e",[e],p,u)
            require(row["allow_ai_processing"] and journal_privacy.entry_is_eligible(row),"learning flag changed")
            require(query("SELECT memory_text,status FROM legacy30_memories WHERE id=%s",m)==
                    {"memory_text":text,"status":"approved"},"memory content changed")
        recall_expected(True)
        change(cur,u,p,"memory",m,True)
        require(e in mask().entries and d in mask().documents,"memory/source closure")
        require(public(mask(),cur,p)["labels"]["memory"].get(m),"owner controls")
        recall_expected(False)
        change(cur,u,p,"memory",m,False)
        recall_expected(True)
    require(conn.execute("SELECT 1 FROM users WHERE id=%s",(u,)).fetchone() is None,"rollback")
    conn.commit()


def http_check(conn,src,owner,profile,entry,journal):
    """Use Flask's in-process client. No listener, provider, app boot or worker."""
    from flask import Flask, abort, request, session
    from flask_login import LoginManager, UserMixin
    from psycopg.rows import dict_row
    import secrets
    app=Flask("legacy30_smoke")
    app.secret_key=secrets.token_bytes(32)
    app.testing=True
    manager=LoginManager(app)
    @manager.user_loader
    def login(user_id):
        if user_id!=owner:
            return None
        u=UserMixin()
        u.id=owner
        return u
    class TestDatabase:
        def cursor(self):
            return conn.cursor(row_factory=dict_row)
    @contextmanager
    def use_db():
        yield TestDatabase()
    mod=types.ModuleType("database")
    mod.database_connection=use_db
    # Use the project's own CSRF function, without importing worker startup.
    tree=ast.parse((src/"webapp.py").read_text())
    guard=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="protect_post_requests")
    ns={"app":app,"session":session,"abort":abort,"secrets":secrets,"request":request}
    exec(compile(ast.Module(body=[guard],type_ignores=[]),"webapp.py","exec"),ns)
    with patch.dict(sys.modules,{"database":mod}):
        from recall_routes import recall_bp
        app.register_blueprint(recall_bp)
        client=app.test_client()
        url="/api/recall"
        require(client.get(url).status_code==401,"authentication guard")
        csrf=secrets.token_hex(16)
        with client.session_transaction() as state:
            state.update(_user_id=owner,_fresh=True,_csrf_token=csrf,profile_id=profile)
        state=client.get(url)
        require(state.status_code==200 and "no-store" in state.headers["Cache-Control"],"Recall GET")
        body=dict(kind="entry",target=entry,block="1",profile=profile,revision=str(state.json["revision"]))
        require(client.post(url,data=body).status_code==403,"CSRF guard")
        body["_csrf_token"]=csrf
        require(client.post(url,data={**body,"profile":"wrong"}).status_code==409,"changed profile")
        changed=client.post(url,data=body)
        require(changed.status_code==200 and entry in changed.json["blocked"]["entry"],"entry POST")
        require(client.post(url,data=body).status_code==409,"stale revision")
        book=dict(body,kind="journal",target=journal,revision=str(changed.json["revision"]))
        blocked=client.post(url,data=book).json
        require(journal in blocked["blocked"]["journal"],"journal off")
        book.update(block="0",revision=str(blocked["revision"]))
        restored=client.post(url,data=book).json
        require(journal not in restored["blocked"]["journal"] and entry in restored["blocked"]["entry"],"independent entry survives journal restore")
        body.update(revision=str(restored["revision"]),block="0")
        require(client.post(url,data=body).json["blocked"]["entry"]==[],"entry restored")
