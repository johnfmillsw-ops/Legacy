"""Owner-scoped recall controls. Only the owner endpoints can modify a policy."""
from __future__ import annotations
import json
from recall_rules import Rules, resolve


class Conflict(Exception):
    pass


def read(cur, owner, profile, lock=False):
    if lock:
        cur.execute("SELECT id FROM profiles WHERE id=%s AND owner_id=%s FOR UPDATE", (profile,owner))
        if not cur.fetchone():
            raise PermissionError("Profile access denied.")
    cur.execute("""SELECT r.revision, legacy30_read(r.rules,'rules/'||p.id) AS rules
                   FROM profiles p LEFT JOIN legacy30_recall r ON r.profile_id=p.id
                   WHERE p.id=%s AND p.owner_id=%s""",(profile,owner))
    row=cur.fetchone()
    if not row:
        raise PermissionError("Profile access denied.")
    if row["revision"] is None:
        return Rules()
    return Rules.read(row["revision"],json.loads(row["rules"]))


def change(cur, owner, profile, kind, target, blocked, revision=None, aliases=None):
    rules=read(cur,owner,profile,lock=True)
    if revision is not None and revision != rules.revision:
        raise Conflict("Access changed in another tab. Refresh before trying again.")
    # Scope all item IDs to the authenticated profile, including drafts.
    if kind in ("entry","journal","memory"):
        if kind == "entry":
            q="""SELECT e.id FROM journal_entries e JOIN journals j ON j.id=e.journal_id
                 WHERE e.id=%s AND j.profile_id=%s FOR UPDATE OF e"""
        elif kind == "journal":
            q="SELECT id FROM journals WHERE id=%s AND profile_id=%s FOR UPDATE"
        else:
            q="SELECT id FROM structured_memories WHERE id=%s AND profile_id=%s FOR UPDATE"
        cur.execute(q,(target,profile))
        if not cur.fetchone() and not (not blocked and target in rules.dump()[kind]):
            raise PermissionError("Source unavailable.")
    previous=rules.dump()
    rules.update(kind,target,blocked,aliases)
    if kind=="memory":
        if not blocked:
            rules.parent.pop(target,None)
        else:
            cur.execute("""SELECT e.id FROM structured_memories m
                           LEFT JOIN knowledge_chunks c ON c.id=m.source_chunk_id
                           JOIN journal_entries e ON e.document_id=COALESCE(m.source_document_id,c.document_id) JOIN journals j ON j.id=e.journal_id
                           WHERE m.profile_id=%s AND j.profile_id=m.profile_id AND m.id=%s""",(profile,target))
            entry=cur.fetchone()
            if entry:
                rules.parent[target]=entry["id"]
    return save_rules(cur,profile,rules,previous)


def save_rules(cur,profile,rules,previous):
    """Use after locking the owner profile and checking selected sources."""
    if previous!=rules.dump():
        cur.execute("""INSERT INTO legacy30_recall(profile_id,revision,rules)
                       VALUES (%s,1,legacy30_seal(%s,'rules/'||%s::text))
                       ON CONFLICT(profile_id) DO UPDATE
                       SET rules=excluded.rules,revision=legacy30_recall.revision+1,changed_utc=clock_timestamp()
                       RETURNING revision""",(profile,json.dumps(rules.dump(),ensure_ascii=False),profile))
        rules.revision=cur.fetchone()["revision"]
    return rules


def load(cur,owner,profile,rules=None):
    if rules is None:
        rules=read(cur,owner,profile)
    if not rules:
        return resolve(rules)
    def rows(query):
        cur.execute(query,(profile,))
        return cur.fetchall()
    topics=bool(rules.topics)
    # No content scan for a manual journal/entry/memory restriction.
    books=rows("SELECT id,title,subtitle FROM journals WHERE profile_id=%s") if topics else []
    entries=rows("SELECT e.id,e.journal_id,e.document_id"+(",e.title,e.content" if topics else "")+
                 " FROM legacy30_entries e JOIN journals j ON j.id=e.journal_id WHERE j.profile_id=%s")
    mems=rows("SELECT m.id,COALESCE(m.source_document_id,c.document_id) AS source_document_id"+
              (",m.memory_text,m.source_excerpt" if topics else "")+
              " FROM legacy30_memories m LEFT JOIN knowledge_chunks c ON c.id=m.source_chunk_id WHERE m.profile_id=%s")
    docs=rows("SELECT id,title,original_text FROM legacy30_documents WHERE profile_id=%s") if topics else []
    turns=rows("""SELECT t.entry_id,t.content FROM legacy30_turns t JOIN journal_entries e
                  ON e.id=t.entry_id JOIN journals j ON j.id=e.journal_id
                  WHERE j.profile_id=%s""") if topics else []
    voices=rows("SELECT id,document_id"+(",title,transcript" if topics else "")+
                " FROM voice_journals WHERE profile_id=%s")
    try:
        semantic=related_documents(cur,profile,rules.topics)
        fallback=False
    except (ImportError, RuntimeError, OSError, ValueError):
        # Failed model loading must not grant access. Keep the rule editable.
        semantic={d["id"] for d in docs}
        fallback=True
    mask=resolve(rules,books,entries,turns,mems,docs,voices,semantic)
    if fallback:
        mask.entries.update(e["id"] for e in entries)
        mask.memories.update(m["id"] for m in mems)
        mask.voices.update(v["id"] for v in voices)
    mask.semantic_unavailable=fallback
    return mask


# A server-side identity marker. A string, a submitted flag and even a
# matching owner ID are insufficient: Friends' Guidance also knows that ID.
OWNER_CONTEXT = object()


def private_mask(cur, owner, profile):
    """Authenticated owner only. Manual switches limit outside disclosure.

    Explicit topic requests stay in force. Preserve the full revision so
    changes while preparing an answer still invalidate in-flight work.
    read() verifies the owner and profile before either path sees data.
    """
    saved = read(cur, owner, profile)
    private = Rules(revision=saved.revision, topics=saved.topics.copy())
    return load(cur, owner, profile, private)


def audience_mask(cur, owner, profile, audience=None):
    # Shared retrieval, including API callers, is restricted by default.
    if audience is OWNER_CONTEXT:
        return private_mask(cur, owner, profile)
    return load(cur, owner, profile)


def current(owner, profile, *, audience=None):
    from database import database_connection
    with database_connection() as conn, conn.cursor() as cur:
        return audience_mask(cur, owner, profile, audience)


def assert_current(owner,profile,revision):
    from database import database_connection
    with database_connection() as conn,conn.cursor() as cur:
        if read(cur,owner,profile).revision!=revision:
            raise PermissionError("Recall access changed. Please try again.")


def public(mask,cur=None,profile=None):
    labels={}
    if cur is not None:
        for category,query in {
            "journal":"SELECT id,title AS label FROM journals WHERE profile_id=%s AND id=ANY(%s::text[])",
            "entry":"SELECT e.id,COALESCE(NULLIF(e.title,''),e.entry_date::text) AS label FROM legacy30_entries e JOIN journals j ON e.journal_id=j.id WHERE j.profile_id=%s AND e.id=ANY(%s::text[])",
            "memory":"SELECT id,left(memory_text,65) AS label FROM legacy30_memories WHERE profile_id=%s AND id=ANY(%s::text[])"
        }.items():
            ids=mask.rules.dump()[category]
            if ids:
                cur.execute(query,(profile,ids))
                labels[category]={row["id"]: category.title()+" · "+str(row["label"])[:70] for row in cur.fetchall()}
    return dict(labels=labels,revision=mask.rules.revision, manual=mask.rules.dump(),
        paused=getattr(mask,"semantic_unavailable",False), blocked={
        "journal":sorted(mask.journals), "entry":sorted(mask.entries),
        "memory":sorted(mask.memories)}, counts={
        "entries":len(mask.entries),"memories":len(mask.memories),
        "documents":len(mask.documents),"recordings":len(mask.voices)})


def safe_profile(profile):
    # Mixed-provenance summaries and previous replies can repeat blocked events.
    # Keep structured settings. All narrative evidence must come through retrieval.
    return {k:profile[k] for k in ("consent","guidance_perspective","meta","subject")
            if k in profile}


def trait_context(profile_id,owner_id):
    """Allow scale names and numbers only. No narrative evidence or quotation."""
    from personality_framework import TRAITS
    from database import database_connection
    from math import isfinite
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT s.trait_key,s.expression_score,s.evidence_confidence
                       FROM personality_trait_profiles s JOIN profiles p ON s.profile_id=p.id
                       WHERE p.id=%s AND p.owner_id=%s
                         AND p.profile_data->'consent'->'has_consent'='true'::jsonb
                         AND p.profile_data->'consent'->'allow_remote_processing'='true'::jsonb
                       ORDER BY s.trait_key""",(profile_id,owner_id))
        traits=[]
        for row in cur.fetchall():
            score=row["expression_score"]
            confidence=row["evidence_confidence"]
            if row["trait_key"] not in TRAITS or score is None or confidence is None:
                continue
            if all(isfinite(float(n)) and 0<=float(n)<=100 for n in (score,confidence)):
                traits.append([row["trait_key"],round(float(score),1),round(float(confidence),1)])
    if not traits:
        return ""
    return ("General tendencies only. Never infer a specific life event from a trait. "
            "Trait, expression and evidence confidence out of 100: "+json.dumps(traits))


from functools import lru_cache

@lru_cache(maxsize=16)
def topic_vectors(names):
    from embeddings import embed_texts
    return embed_texts(list(names))


def related_documents(cur,profile,topics):
    """Extend explicit matching with the same offline MiniLM index used by Legacy."""
    if not topics:
        return set()
    cur.execute("""SELECT EXISTS(SELECT 1 FROM knowledge_chunks c JOIN knowledge_documents d
                  ON d.id=c.document_id WHERE d.profile_id=%s AND c.embedding IS NOT NULL) AS available""",(profile,))
    if not cur.fetchone()["available"]:
        return set()
    from embeddings import MODEL_NAME
    names=list(dict.fromkeys(t for values in topics.values() for t in values))
    vectors=topic_vectors(tuple(names))
    ids=set()
    for vector in vectors:
        query=json.dumps([float(n) for n in vector])
        cur.execute("""SELECT DISTINCT c.document_id FROM knowledge_chunks c JOIN knowledge_documents d
                       ON d.id=c.document_id WHERE d.profile_id=%s AND c.embedding IS NOT NULL
                       AND (c.embedding_model IS DISTINCT FROM %s OR (c.embedding <=> %s::vector) <= 0.56)""",
                    (profile,MODEL_NAME,query))
        ids.update(x["document_id"] for x in cur.fetchall())
    return ids


def shared_masks(cur,owner):
    cur.execute("SELECT id FROM profiles WHERE owner_id=%s",(owner,))
    profiles=[row["id"] for row in cur.fetchall()]
    return [load(cur,owner,p) for p in profiles]
