"""Legacy 3.0. Recall is independent of consent, analysis and explicit shares.

Rules only subtract authority. This module does not read or write personality
state. It is also used by the isolated tests without importing the application.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import re
import unicodedata


def words(value):
    s = unicodedata.normalize("NFKD", value or "").casefold()
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", s, re.UNICODE))


def topic_name(value):
    if type(value) is not str or len(value) > 180 or len(value.split()) > 20:
        raise ValueError("Give a specific topic, up to 20 words.")
    text = " ".join(value.strip(" \t\r\n.!?").strip('"“”').split())
    key = words(text)
    if not key or key in {"all","everything","it","them","the","a","anything"}:
        raise ValueError("Name the topic you want to change.")
    return text


def matches(value, term):
    """Whole words or phrases ignoring case, accents, punctuation and simple plurals."""
    want = words(term)
    if not value or not want:
        return False
    choices = {want}
    if len(want.split()[-1]) >= 3:
        if want.endswith("ies"):
            choices.add(want[:-3]+"y")
        elif want.endswith("s") and not want.endswith("ss"):
            choices.add(want[:-1])
        else:
            choices.add(want+"s")
            if want.endswith("y"):
                choices.add(want[:-1]+"ies")
    body = " "+words(value)+" "
    return any(" "+w+" " in body for w in choices)


@dataclass
class Rules:
    revision: int = 0
    journals: set = field(default_factory=set)
    entries: set = field(default_factory=set)
    memories: set = field(default_factory=set)
    topics: dict = field(default_factory=dict)
    parent: dict = field(default_factory=dict)

    def __bool__(self):
        return bool(self.journals or self.entries or self.memories or self.topics)

    def dump(self):
        return {"journal":sorted(self.journals),"entry":sorted(self.entries),
                "memory":sorted(self.memories),"topic":self.topics.copy(),"parent":self.parent.copy()}

    @classmethod
    def read(cls, revision, data):
        return cls(revision, set(data["journal"]), set(data["entry"]),
                   set(data["memory"]), data["topic"].copy(),data.get("parent",{}).copy())

    def update(self, kind, target, block, aliases=None):
        if type(block) is not bool:
            raise ValueError("Invalid access choice.")
        if kind == "topic":
            text = topic_name(target)
            key = words(text)
            if block:
                if aliases is not None and (type(aliases) is not list or len(aliases)>12):
                    raise ValueError("Use up to 12 related terms.")
                earlier = self.topics.get(key, [text])
                phrases = [text]+[topic_name(t) for t in (aliases or [])] if aliases is not None else earlier
                self.topics[key] = list(dict.fromkeys(phrases))
            else:
                self.topics.pop(key,None)
        else:
            bucket = {"entry":self.entries,"memory":self.memories,"journal":self.journals}.get(kind)
            if bucket is None or not isinstance(target,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",target):
                raise ValueError("Invalid access target.")
            (bucket.add if block else bucket.discard)(target)

    def hit(self,*values):
        return any(matches(value,phrase) for terms in self.topics.values()
                   for phrase in terms for value in values if value)


@dataclass
class Mask:
    rules: Rules
    journals: set = field(default_factory=set)
    entries: set = field(default_factory=set)
    memories: set = field(default_factory=set)
    documents: set = field(default_factory=set)
    voices: set = field(default_factory=set)

    def __bool__(self):
        return bool(self.rules)

    def reject(self, kind, key, parent=None):
        groups={"journal":self.journals,"journal_entry":self.entries,"entry":self.entries,
                "structured_memory":self.memories,"memory":self.memories,
                "knowledge_document":self.documents,"voice_journal":self.voices}
        return (key in groups.get(kind,set()) or (parent and parent in self.documents)) or False


def resolve(rules, journals=(), entries=(), turns=(), memories=(), docs=(), voices=(), related=()):
    """Resolve all deny paths at use time. No persistent rule depends on search rankings."""
    mask=Mask(rules,set(rules.journals),set(rules.entries),set(rules.memories))
    if not rules:
        return mask
    mask.documents.update(related)
    mask.entries.update(rules.parent.values())
    for j in journals:
        if rules.hit(j.get("title"),j.get("subtitle")):
            mask.journals.add(j["id"])
    for t in turns:
        if rules.hit(t.get("content")):
            mask.entries.add(t["entry_id"])
    for d in docs:
        if rules.hit(d.get("title"),d.get("original_text")):
            mask.documents.add(d["id"])
    for e in entries:
        if e["journal_id"] in mask.journals or rules.hit(e.get("title"),e.get("content")):
            mask.entries.add(e["id"])
        if e["id"] in mask.entries and e.get("document_id"):
            mask.documents.add(e["document_id"])
    for v in voices:
        if rules.hit(v.get("title"),v.get("transcript")) and v.get("document_id"):
            mask.documents.add(v["document_id"])
    # A passage, a title or a sibling quotation can otherwise reveal the
    # withheld memory. Suppress the whole source in recall, not in learning.
    for m in memories:
        if m["id"] in mask.memories or rules.hit(m.get("memory_text"),m.get("source_excerpt")):
            mask.memories.add(m["id"])
            if m.get("source_document_id"):
                mask.documents.add(m["source_document_id"])
    for e in entries:
        if e.get("document_id") in mask.documents:
            mask.entries.add(e["id"])
    for v in voices:
        if v.get("document_id") in mask.documents or rules.hit(v.get("title"),v.get("transcript")):
            mask.voices.add(v["id"])
    for m in memories:
        if m.get("source_document_id") in mask.documents:
            mask.memories.add(m["id"])
    return mask
