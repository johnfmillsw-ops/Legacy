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

def claim(value,ref=True):
    return {"rank":"normal","references":[{}] if ref else [],"mainsnak":{"snaktype":"value","datavalue":{"value":value}}}
def entity(name="Historical Philosopher",year=1700):
    return {"id":"Q12345","labels":{"en":{"value":name}},"aliases":{"en":[{"value":"Old Thinker"}]},
            "claims":{"P31":[claim({"id":"Q5"})],"P106":[claim({"id":"Q4964182"})],
                      "P570":[claim({"time":f"{year:+05d}-01-01T00:00:00Z","precision":9})]},
            "sitelinks":{"enwiki":{"title":name}}}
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
    def test_exact_plato_zero_external(self):
        self.assertEqual(prep.resolve_public("Plato",lambda **_:self.fail("External lookup"))["id"],"wd-q859")
        self.assertEqual(len(prep.validate_questions(prep._bank_for("wd-q859"))),100)
    def test_eligibility(self):
        self.assertEqual(prep.historical_figure(entity(),"Old Thinker")["id"],"wd-q12345")
        self.assertIsNone(prep.historical_figure(entity(),"Unrelated"))
        self.assertEqual(prep.historical_figure(entity(year=2000),"Old Thinker")["death_year"],2000)
        missing=entity();missing["claims"]["P570"]=[]
        self.assertIsNone(prep.historical_figure(missing,"Old Thinker")["death_year"])
        other=entity();other["claims"]["P106"]=[]
        self.assertIsNone(prep.historical_figure(other,"Old Thinker"))
    def test_public_lookup_never_registers_a_new_person(self):
        db=DB()
        class EmptyCursor:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def execute(self,*args):pass
            def fetchall(self):return []
        with patch.object(db,"cursor",return_value=EmptyCursor()), \
             patch.object(prep,"find_philosopher",return_value=None), \
             patch.object(prep,"resolve_public",side_effect=AssertionError("External lookup")), \
             patch.object(prep,"register_verified",side_effect=AssertionError("Registration")):
            with self.assertRaises(CatalogUnavailable):
                prep.resolve_figure(db.factory,"Unlisted thinker",lambda conn:None)

    def test_typo_suggestions_not_substitution(self):
        self.assertEqual(prep.nearby_names("Palto",[("Plato","Plato"),("Musashi","Musashi")]),["Plato"])
        def fake(**kw):
            return {"search":[{"id":"Q12345"}]} if kw["action"]=="wbsearchentities" else {"entities":{"Q12345":entity("Historical Philosopher")}}
        with self.assertRaises(prep.NameSuggestions) as cm:
            prep.resolve_public("Historial Philosopher",fake)
        self.assertEqual(cm.exception.names,["Historical Philosopher"])
    def test_actual_marcus_public_metadata_contract(self):
        # Public Wikidata Q1430 is human, has philosopher occupation Q4964182,
        # referenced death 180 CE, and an English Wikipedia article.
        # Deliberately use the documented external IDs, not production code constants.
        item=entity("Marcus Aurelius",180)
        item["id"]="Q1430"
        item["claims"]["P106"]=[claim({"id":"Q82955"}),claim({"id":"Q4964182"})]
        item["claims"]["P570"]=[claim({"time":"+00000000180-03-17T00:00:00Z","precision":11})]
        item["aliases"]={"en":[{"value":"Marcus Aurelius Antoninus"}]}
        calls=[]
        def lookup(**kw):
            calls.append(kw)
            if kw["action"]=="wbsearchentities":
                return {"search":[{"id":"Q1430","label":"Marcus Aurelius","match":{"text":"Marcus Aurelius"}},{"id":"Q999999","label":"Another Marcus"}]}
            self.assertEqual(kw["ids"],"Q1430")
            return {"entities":{"Q1430":item}}
        result=prep.resolve_public("Marcus Aurelius",lookup)
        self.assertEqual(result["id"],"wd-q1430")
        self.assertEqual(result["death_year"],180)
        self.assertEqual(len(calls),2)
        # A malformed provider/catalog fixture must not pass by accepting our
        # former incorrect identifier.
        item["claims"]["P106"]=[claim({"id":"Q496418"})]
        self.assertIsNone(prep.historical_figure(item,"Marcus Aurelius"))
        self.assertIn("Marcus Aurelius",prep.nearby_names("Marcus arils",[("Marcus Aurelius","Marcus Aurelius")]))
    def test_invalid_name(self):
        for name in ("","<script>","https://example.com","Write me a story\n<script>"):
            with self.assertRaises(ValueError):prep.clean_name(name)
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
