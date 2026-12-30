"""Pure offline tests; psycopg is stubbed only when not installed."""
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import sys, types, unittest, os, json
try:
    import psycopg.rows
except ImportError:
    pg=types.ModuleType("psycopg")
    rows=types.ModuleType("psycopg.rows");rows.dict_row=object()
    pg.rows=rows;sys.modules["psycopg"]=pg;sys.modules["psycopg.rows"]=rows
import philosopher_catalog_preparation as prep
from philosopher_catalog import CatalogUnavailable


class CursorAttached:
    """Small relational fixture for new-book release checks."""
    def __init__(self):
        import sqlite3, hashlib
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.create_function("btrim",1,str.strip)
        self.db.create_function("sha256",1,lambda data:hashlib.sha256(data).digest() if data else None)
        self.db.create_function("encode",2,lambda data,fmt:data.hex() if data else None)
        self.db.create_function("octet_length",1,lambda data:len(data) if data else None)
        self.db.executescript("""
            CREATE TABLE philosopher_catalog(id,display_name,review_state,framework);
            CREATE TABLE philosopher_aliases(alias_key,philosopher_id);
            CREATE TABLE philosopher_assets(philosopher_id,kind,language,state,review_state,
                                           portrait_data,sha256,byte_size,mime_type);
            CREATE TABLE philosopher_questions(philosopher_id,language,ordinal);
            INSERT INTO philosopher_catalog VALUES ('writer','A Writer','approved','A distinctive style');
            INSERT INTO philosopher_aliases VALUES ('pen name','writer');
            INSERT INTO philosopher_assets VALUES ('writer','questions','en','ready','approved',NULL,NULL,NULL,NULL);
            INSERT INTO philosopher_questions VALUES ('writer','en',1);
        """)
        blob=b'fixture'
        self.db.execute("INSERT INTO philosopher_assets VALUES ('writer','portrait','und','ready','approved',?,?,?,'image/webp')",
                        (blob,hashlib.sha256(blob).hexdigest(),len(blob)))
    def execute(self,sql,params=()):
        self.c=self.db.execute(sql.split(" FOR SHARE OF")[0].replace("%s","?"),params)
    def fetchone(self):
        row=self.c.fetchone()
        return dict(row) if row else None
    def fetchall(self):
        return list(map(dict,self.c.fetchall()))


class Cursor:
    def __init__(self,db):self.db=db;self.result=None
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def execute(self,query,params=None):
        if "COUNT(*)" in query:self.result={"n":self.db.count}
        elif "pg_advisory" in query:pass
        elif "AS has_questions" in query:self.result={"has_questions":bool(self.db.saved)}
        elif "SET state='missing'" in query:
            assert self.db.row["state"]=="failed" and not self.db.saved
            self.db.row={"state":"missing","review_state":"pending","expired":False,"has_bytes":False}
        else:raise AssertionError(query)
    def fetchone(self):return self.result
class DB:
    def __init__(self):self.open=0;self.count=0;self.row=None;self.provider_calls=[];self.claims=0;self.failure=False;self.saved=[];self.generated=None
    @contextmanager
    def factory(self):
        self.open+=1
        try:yield self
        finally:self.open-=1
    @contextmanager
    def transaction(self):yield
    def cursor(self,**kw):return Cursor(self)
    def approved(self,*args,**kwargs):return {"id":"test","display_name":"Test philosopher","framework":"Reflective questions"}
    def state(self,*args):return self.row
    def figure(self,*args):return {"id":"test","guided_ready":self.row is not None and self.row["state"]=="ready" and self.row["review_state"]=="approved"}
    def claim(self,*args):
        self.claims+=1;self.count+=1;self.row={"state":"generating","review_state":"pending","expired":False,"has_bytes":False}
        return {"status":"claimed","lease_token":"test-token"}
    def finish(self,*args):
        self.saved=list(args[-1])
        self.row={"state":"ready","review_state":"pending","has_bytes":True,"expired":False}
    def review(self,*args):
        self.row["review_state"]="approved"
    def fail(self,*args):self.row={"state":"failed","expired":False,"review_state":"pending","has_bytes":False}
    def provider(self,kind,figure):
        assert self.open==0,"DB connection held during provider"
        self.provider_calls.append(kind)
        if self.failure:raise ValueError("mock provider failure")
        return self.generated if self.generated is not None else [f"What do you think about example {i}?" for i in range(100)]
class Offline(unittest.TestCase):
    def test_four_distinct_journal_openings(self):
        seeds=Path(__file__).parent/"philosopher_seed"
        all_questions=set()
        identities=(("wd-q9358","nietzsche"),("wd-q9215","freud"),
                    ("wd-q991","dostoevsky"),("wd-q1399","machiavelli"))
        for person,stem in identities:
            profile=json.loads((seeds/(stem+".json")).read_text(encoding="utf-8"))
            self.assertEqual(profile["id"],person)
            self.assertIn(profile["display_name"],profile["aliases"])
            self.assertTrue(profile["framework"].startswith("I speak as "+profile["display_name"]))
            questions=prep._bank_for(person)
            self.assertEqual(len(questions),100)
            self.assertRegex(questions[0],r"\bI\b")
            self.assertEqual(questions[0].count("?"),1)
            all_questions.update(q.casefold() for q in questions)
            self.assertEqual((seeds/(stem+".webp")).read_bytes()[8:12],b"WEBP")
        self.assertEqual(len(all_questions),400)

    def test_packaged_bank(self):
        self.assertEqual(len(prep.validate_questions(prep._bank_for("wd-q859"))),100)

    def test_owner_selection(self):
        from philosopher_catalog import selectable_figures
        cur=CursorAttached()
        self.addCleanup(cur.db.close)
        result,=selectable_figures(cur)
        self.assertEqual(result["aliases"],["pen name"])
        self.assertEqual(selectable_figures(cur,figure_id="writer")[0]["display_name"],"A Writer")
        with self.assertRaises(CatalogUnavailable):
            selectable_figures(cur,figure_id="unlisted")
        self.assertEqual(selectable_figures(cur,"fr"),[])

    def test_incomplete_assets_hidden_and_cannot_be_selected(self):
        from philosopher_catalog import selectable_figures
        for change in (
            "UPDATE philosopher_catalog SET review_state='pending'",
            "UPDATE philosopher_catalog SET review_state='disabled'",
            "UPDATE philosopher_catalog SET framework=''",
            "UPDATE philosopher_assets SET portrait_data=NULL",
            "UPDATE philosopher_assets SET sha256='mismatch'",
            "UPDATE philosopher_assets SET state='failed' WHERE kind='questions'",
            "UPDATE philosopher_assets SET review_state='pending' WHERE kind='portrait'",
            "DELETE FROM philosopher_questions",
            "UPDATE philosopher_questions SET ordinal=2",
        ):
            with self.subTest(change=change):
                cur=CursorAttached()
                self.addCleanup(cur.db.close)
                cur.db.execute(change)
                self.assertEqual(selectable_figures(cur),[])
                with self.assertRaises(CatalogUnavailable):
                    selectable_figures(cur,figure_id="writer")

    def test_collection_only(self):
        source=Path(__file__).with_name("philosopher_journal_routes.py").read_text()
        self.assertNotIn('post("/resolve")',source)
        self.assertNotIn('post("/prepare")',source)
        self.assertFalse(hasattr(prep,"register_verified"))
        self.assertFalse(hasattr(prep,"resolve_public"))

    def test_new_schema_uses_owner_review(self):
        sql=Path(__file__).with_name("philosopher_journals_migration.sql").read_text()
        rule=sql.split("CONSTRAINT philosopher_catalog_check CHECK (",1)[1].split(");",1)[0]
        self.assertIn("reviewed_by IS NOT NULL",rule)
        self.assertNotIn("death_year",rule)
        self.assertNotIn("historical_reference",rule)

    def test_asset_claim_and_cost_controls(self):
        db=DB()
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"true","LEGACY_PHILOSOPHER_ASSET_DAILY_LIMIT":"2","XAI_API_KEY":"mock"}):
            run=lambda confirmed=True:prep.prepare_asset(db.factory,"test","questions",lambda c:None,confirmed,db.provider)
            with self.assertRaises(PermissionError):run(False)
            self.assertEqual(db.claims,0)
            self.assertEqual(run()["status"],"available")
            self.assertEqual(run()["status"],"available")
            self.assertEqual(db.provider_calls,["questions"])
            db.row={"state":"generating","expired":False,"review_state":"pending","has_bytes":False}
            self.assertEqual(run()["status"],"in_progress")
            db.row=None;db.failure=True
            with self.assertRaises(CatalogUnavailable):run()
            self.assertEqual(run()["status"],"needs_review")
            self.assertEqual(len(db.provider_calls),2)
            db.row=None
            with self.assertRaises(PermissionError):run()
            self.assertEqual(len(db.provider_calls),2)
    def test_plato_free_bank_even_when_generation_off(self):
        db=DB()
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"false","XAI_API_KEY":""}):
            result=prep.prepare_asset(db.factory,"wd-q859","questions",lambda c:None,True,db.provider)
            self.assertEqual(result["status"],"available")
            self.assertFalse(db.provider_calls)
    def test_marcus_failed_empty_bank_recovered_without_provider(self):
        db=DB()
        db.fail()
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"false","XAI_API_KEY":""}):
            run=lambda:prep.prepare_asset(db.factory,"wd-q1430","questions",lambda c:None,True,db.provider)
            self.assertEqual(run()["status"],"available")
            self.assertEqual(len(db.saved),100)
            self.assertEqual(run()["status"],"available")
            self.assertEqual(db.claims,1)
            self.assertFalse(db.provider_calls)
    def test_existing_failed_bank_with_content_is_preserved(self):
        db=DB();db.fail();db.saved=["Existing question?"]
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review):
            result=prep.prepare_asset(db.factory,"wd-q1430","questions",lambda c:None,True,db.provider)
            self.assertEqual(result["status"],"needs_review")
            self.assertEqual(db.saved,["Existing question?"])
            self.assertEqual(db.claims,0)
            self.assertFalse(db.provider_calls)
    def test_valid_partial_bank_and_truncated_json(self):
        good=[f"What did experience {i} teach you?" for i in range(99)]
        self.assertEqual(prep.usable_questions(good+[good[0],"Incomplete",None]),good)
        full=json.dumps({"questions":good[:60]+["An incomplete question we never received?"]})
        self.assertEqual(prep.parse_questions(full[:-16],"length"),good[:60])
        with self.assertRaises(json.JSONDecodeError):
            prep.parse_questions(full[:-16],"stop")
    def test_short_bank_saved_pending_and_never_retried(self):
        db=DB();db.generated=[f"What did experience {i} teach you?" for i in range(49)]
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"true","XAI_API_KEY":"mock"}):
            run=lambda:prep.prepare_asset(db.factory,"test","questions",lambda c:None,True,db.provider)
            self.assertEqual(run()["status"],"needs_review")
            self.assertEqual(len(db.saved),49)
            self.assertEqual(db.row["review_state"],"pending")
            self.assertEqual(run()["status"],"needs_review")
            self.assertEqual(db.provider_calls,["questions"])
    def test_valid_partial_bank_is_available(self):
        db=DB();db.generated=[f"What did experience {i} teach you?" for i in range(75)]+["Not a question",None]
        with patch.multiple(prep,_approved=db.approved,_existing_state=db.state,figure_status=db.figure,
                            claim_asset=db.claim,finish_questions=db.finish,fail_asset=db.fail,
                            review_asset=db.review),patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"true","XAI_API_KEY":"mock"}):
            run=lambda:prep.prepare_asset(db.factory,"test","questions",lambda c:None,True,db.provider)
            self.assertEqual(run()["status"],"available")
            self.assertEqual(len(db.saved),75)
            self.assertEqual(db.row["review_state"],"approved")
            self.assertEqual(run()["status"],"available")
            self.assertEqual(db.provider_calls,["questions"])
    def test_one_provider_call_structured_response(self):
        calls=[];options=[]
        good=[f"What did experience {i} teach you?" for i in range(60)]
        def create(**kw):
            calls.append(kw)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                finish_reason="stop",message=types.SimpleNamespace(content=json.dumps({"questions":good})))])
        client=types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
        def with_options(**kw):options.append(kw);return client
        fake=types.ModuleType("llm");fake.DEFAULT_MODEL="existing-model";fake._get_client=lambda:types.SimpleNamespace(with_options=with_options)
        with patch.dict(sys.modules,{"llm":fake}):
            self.assertEqual(prep._provider("questions",{"id":"test","display_name":"Test philosopher","framework":"Reflection"}),good)
        self.assertEqual(len(calls),1)
        self.assertEqual(options,[{"max_retries":0,"timeout":65.0}])
        self.assertEqual(calls[0]["max_completion_tokens"],5000)
        self.assertEqual(calls[0]["model"],"existing-model")
        self.assertTrue(calls[0]["response_format"]["json_schema"]["strict"])
    def test_invalid_bank(self):
        for questions in (["Duplicate?"]*100,["Not a question"]*100,["Only one?"]):
            with self.assertRaises(ValueError):prep.validate_questions(questions)
if __name__=="__main__":unittest.main(verbosity=2)
