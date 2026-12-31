"""Zero-network regression tests. Run python3 -B -m unittest test_recall_30."""
import json
import unittest
from unittest.mock import patch

from recall_rules import matches, Rules, resolve
from recall_store import change, read, load, public, Conflict, safe_profile


class SwitchTests(unittest.TestCase):
    def test_entry_is_independent(self):
        rules=Rules()
        rows=[{"id":"a","journal_id":"book"},{"id":"b","journal_id":"book"}]
        rules.update("entry","a",True)
        self.assertEqual(resolve(rules,entries=rows).entries,{"a"})
        rules.update("entry","a",False)
        self.assertFalse(resolve(rules,entries=rows).entries)

    def test_restoring_book_keeps_own_entry_block(self):
        rules=Rules()
        rows=[{"id":"a","journal_id":"book"},{"id":"b","journal_id":"book"}]
        rules.update("entry","a",True)
        rules.update("journal","book",True)
        self.assertEqual(resolve(rules,entries=rows).entries,{"a","b"})
        rules.update("journal","book",False)
        self.assertEqual(resolve(rules,entries=rows).entries,{"a"})

    def test_saved_switches_survive_reload(self):
        rules=Rules()
        rules.update("journal","book",True)
        rules.update("entry","page",True)
        saved=Rules.read(4,json.loads(json.dumps(rules.dump())))
        self.assertEqual(saved.dump(),rules.dump())
        self.assertEqual(resolve(saved,entries=[{"id":"next","journal_id":"book"}]).entries,{"page","next"})

    def test_boundary(self):
        self.assertTrue(matches("École–days!", "ecole days"))
        self.assertTrue(matches("Companies are hiring", "company"))
        self.assertFalse(matches("Cartography","art"))

    def test_aliases_and_profile_summary(self):
        r=Rules()
        r.update("topic","school",True,["teaching","classroom"])
        self.assertTrue(r.hit("A day in the CLASSROOM"))
        self.assertFalse(r.hit("Classical music"))
        self.assertEqual(safe_profile({"entries":["redacted"],"core_summary":"secret","consent":{}}),{"consent":{}})
        r.update("topic","School",False)
        self.assertFalse(r)

    def test_reindex_and_related(self):
        r=Rules(memories={"old"},parent={"old":"e"})
        entries=[dict(id="e",journal_id="j",document_id="new")]
        mask=resolve(r,entries=entries,memories=[dict(id="m2",source_document_id="new")])
        self.assertEqual(mask.memories,{"m2","old"})
        self.assertTrue(mask.reject("knowledge_chunk","c","new"))
        self.assertFalse(mask.reject("memory","other"))

    def test_topic_spans_sources(self):
        r=Rules(topics={"test":["test"]})
        m=resolve(r,journals=[{"id":"j","subtitle":"test"}],
            entries=[{"id":"e","journal_id":"j","document_id":"d"},
                     {"id":"e2","journal_id":"j2","document_id":"d2"},
                     {"id":"e3","journal_id":"j2","document_id":"d3"}],
            turns=[dict(entry_id="e2",content="test")],
            voices=[dict(id="v",transcript="test",document_id="vd")],
            memories=[dict(id="m",source_document_id="vd"),dict(id="m2",source_document_id="d2")],
            related=["d3"])
        self.assertEqual(m.entries,{"e","e2","e3"})
        self.assertEqual(m.documents,{"d","d2","d3","vd"})
        self.assertEqual(m.memories,{"m","m2"})
        self.assertEqual(m.voices,{"v"})

    def test_never_implicitly_authorize(self):
        r=Rules()
        for kind,key,flag in [("entry","../../x",True),("invalid","a",False),("journal","j",1),("topic","  ",True)]:
            with self.assertRaises(ValueError):
                r.update(kind,key,flag)
        self.assertFalse(r)


class LocalCursor:
    """In-memory fixture for the queries used by recall_store.

    Use plain records for offline tests. SQL, locks, source authorization,
    pgvector and encryption are checked separately on local PostgreSQL.
    """
    def __init__(self):
        self.owners={"p":"john","p2":"other","p3":"john"}
        self.journals=[
            dict(id=k,profile_id=p,title=t,subtitle="")
            for k,p,t in [("j","p","Letters"),("j2","p","Later"),
                          ("foreign1","p2","Other"),("foreign2","p3","Other")]]
        self.entries=[]
        self.add_entry("e1","j","Day one","I am hiking","d1",True)
        self.add_entry("e2","j","Day two","Morning","d2",True)
        self.add_entry("e3","j2","Day three","Resting")
        self.add_entry("e4","foreign1","","hiking","f",True)
        self.memories=[
            dict(id=k,profile_id=p,source_document_id=d,memory_text=t,
                 source_excerpt=x,source_chunk_id=None)
            for k,p,d,t,x in [("m1","p","d1","climbing","trail"),
                              ("m2","p","d2","gym","training"),
                              ("m3","p","d1","sibling","same"),
                              ("m4","p2","f","foreign","same")]]
        self.documents=[dict(id="d1",profile_id="p",title="Trip",original_text="hill"),
                        dict(id="d2",profile_id="p",title="Fitness",original_text="training")]
        self.chunks={}
        self.policies={}

    def add_entry(self,key,journal,title="",content="",document=None,enabled=False):
        self.entries.append(dict(id=key,journal_id=journal,title=title,content=content,
                                 document_id=document,allow_ai_processing=enabled))

    def snapshot(self):
        return json.dumps([self.journals,self.entries,self.memories,self.documents,self.chunks],sort_keys=True)

    def execute(self,sql,args=()):
        q=" ".join(sql.lower().split())
        if q.count("%s")!=len(args):
            raise AssertionError("Parameter count changed")
        self.rows=iter(self.query(q,args))

    def query(self,q,args):
        if q.startswith("select id from profiles ") or q.startswith("select r.revision,"):
            profile,owner=args
            if self.owners.get(profile)!=owner:
                return []
            if q.startswith("select id"):
                return [dict(id=profile)]
            return [dict(self.policies.get(profile,dict(revision=None,rules=None)))]
        if q.startswith("insert into legacy30_recall("):
            profile,body,binding=args
            if profile!=binding or "returning revision" not in q:
                raise AssertionError("Bad rule binding")
            revision=self.policies.get(profile,{}).get("revision",0)+1
            self.policies[profile]=dict(revision=revision,rules=body)
            return [dict(revision=revision)]
        profile=args[0] if len(args)==1 or "from structured_memories m " in q else args[1]
        journals=[j for j in self.journals if j["profile_id"]==profile]
        entries=[e for e in self.entries if e["journal_id"] in {j["id"] for j in journals}]
        mems=[dict(m,source_document_id=m["source_document_id"] or self.chunks.get(m["source_chunk_id"]))
              for m in self.memories if m["profile_id"]==profile]
        if q.startswith("select e.id from structured_memories m "):
            if "coalesce(m.source_document_id,c.document_id)" not in q:
                raise AssertionError("Missing chunk link")
            docs={m["source_document_id"] for m in mems if m["id"]==args[1]}
            return [e for e in entries if e["document_id"] and e["document_id"] in docs]
        if q.startswith("select e.id from journal_entries e "):
            return [e for e in entries if e["id"]==args[0]]
        if q.startswith("select id from journals "):
            return [j for j in journals if j["id"]==args[0]]
        if q.startswith("select id from structured_memories "):
            return [m for m in mems if m["id"]==args[0]]
        if "from legacy30_entries e " in q:
            return entries
        if "from legacy30_memories m " in q:
            return mems
        if "from legacy30_documents " in q:
            return [d for d in self.documents if d["profile_id"]==profile]
        if "from legacy30_turns " in q or "from voice_journals " in q:
            return []
        if "from journals where profile_id=" in q:
            return journals
        if q.startswith("select exists(select 1 from knowledge_chunks "):
            return [dict(available=False)]
        raise AssertionError("Unexpected query in offline tests")

    def fetchone(self):
        return next(self.rows,None)
    def fetchall(self):
        return list(self.rows)



class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.cur=LocalCursor()
    def change(self,*args):
        return change(self.cur,'john','p',*args)
    def scope(self):
        return load(self.cur,'john','p')

    def test_defaults(self):
        self.assertFalse(self.scope())
        self.assertEqual(public(self.scope())['revision'],0)

    def test_manual_switches_only_restrict_outside_recall(self):
        from recall_store import audience_mask, OWNER_CONTEXT
        for kind, target in (("entry","e1"), ("journal","j"), ("memory","m1")):
            with self.subTest(kind=kind):
                before = self.cur.snapshot()
                self.change(kind, target, True)
                for viewer in (None, True, "OWNER_CONTEXT", "john", {"owner": True}):
                    outside = audience_mask(self.cur, "john", "p", viewer)
                    self.assertIn("d1", outside.documents)
                    self.assertTrue({"m1","m3"}.issubset(outside.memories))
                own = audience_mask(self.cur, "john", "p", OWNER_CONTEXT)
                self.assertFalse(own)
                self.assertNotIn("d1", own.documents)
                self.assertEqual(own.rules.revision, outside.rules.revision)
                with self.assertRaises(PermissionError):
                    audience_mask(self.cur, "other", "p", OWNER_CONTEXT)
                self.change(kind, target, False)
                self.assertFalse(self.scope())
                self.assertEqual(self.cur.snapshot(), before)

    def test_explicit_topic_request_is_separate(self):
        from recall_store import private_mask
        self.change("entry","e2",True)
        self.change("topic","hiking",True)
        own = private_mask(self.cur,"john","p")
        self.assertEqual(own.documents, {"d1"})
        self.assertEqual(self.scope().documents, {"d1","d2"})

    def test_journal_precedence(self):
        self.change("journal","j",True)
        self.change("entry","e2",True)
        self.change("entry","e2",False)
        self.assertEqual(self.scope().entries,{"e1","e2"})
        self.cur.add_entry("new","j")
        self.assertIn("new",self.scope().entries)
        self.change("journal","j",False)
        self.assertFalse(self.scope())

    def test_manual_under_topic(self):
        self.change("topic","HIKING",True)
        self.change("entry","e1",True)
        self.change("topic","hiking",False)
        self.assertEqual(self.scope().memories,{"m1","m3"})
        self.assertEqual(self.scope().documents,{"d1"})

    def test_topic_future_entries(self):
        self.change("topic","hiking",True)
        self.cur.add_entry("new","j2","Hiking later")
        self.assertEqual(self.scope().entries,{"e1","new"})
        self.assertEqual(read(self.cur,"john","p").revision,1)
        self.change("topic","hiking",False)
        self.assertFalse(self.scope())

    def test_memory_blocks_source_and_siblings(self):
        self.change("memory","m1",True)
        self.assertEqual(self.scope().entries,{"e1"})
        self.assertEqual(self.scope().memories,{"m1","m3"})
        self.change("memory","m1",False)
        self.assertFalse(self.scope())

    def test_chunk_link_survives_missing_document_reference(self):
        self.cur.chunks["chunk1"]="d1"
        self.cur.memories[0].update(source_document_id=None,source_chunk_id="chunk1")
        self.change("memory","m1",True)
        self.assertEqual(self.scope().entries,{"e1"})
        self.assertIn("m3",self.scope().memories)
        self.assertEqual(read(self.cur,"john","p").parent,{"m1":"e1"})

    def test_nonowner_and_profile(self):
        with self.assertRaises(PermissionError):
            read(self.cur,"other","p")
        for k,t in [("journal","foreign1"),("journal","foreign2"),("memory","m4"),("entry","e4")]:
            with self.assertRaises(PermissionError):
                self.change(k,t,True)
        self.assertFalse(self.scope())

    def test_revision_and_idempotence(self):
        self.assertEqual(self.change("topic","hiking",True,0).revision,1)
        self.assertEqual(self.change("topic","hiking",True,1).revision,1)
        with self.assertRaises(Conflict):
            self.change("topic","hiking",False,0)
        self.assertTrue(self.scope())

    def test_model_path(self):
        self.change("topic","fitness routine",True)
        with patch("recall_store.related_documents",return_value={"d2"}):
            self.assertIn("m2",self.scope().memories)
        with patch("recall_store.related_documents",side_effect=RuntimeError):
            state=self.scope()
            self.assertTrue(state.semantic_unavailable)
            self.assertIn("e3",state.entries)
            self.assertIn("m2",state.memories)

    def test_keep_learning_data_intact(self):
        def snapshot():
            return self.cur.snapshot()
        original=snapshot()
        for k,t in [("entry","e1"),("journal","j"),("memory","m1"),("topic","fitness")]:
            self.change(k,t,True)
            self.scope()
            self.change(k,t,False)
        self.assertEqual(original,snapshot())


if __name__=="__main__":
    unittest.main()
