"""Offline regression: no database or provider requests; no model downloads."""
import ast
import copy
import hashlib
import json
import math
from contextlib import contextmanager, nullcontext
from unittest.mock import patch
import re
import subprocess
import sys
import types
import unittest
from pathlib import Path

import philosopher_learning_context as ctx
import philosopher_memory_dedup as dedup

ROOT = Path(__file__).resolve().parent
BASE = "6d2e9e2951b233a0b5015cd9827248609273f399"
PREVIOUS = "4b91f0238f908d21cbe35f8e5f50884b433cc7cb"


def prior_source(name):
    if "--previous-directory" in sys.argv:
        index = sys.argv.index("--previous-directory")
        return (Path(sys.argv[index+1]) / name).read_text()
    return subprocess.check_output(
        ["git", "show", PREVIOUS + ":src/" + name], cwd=ROOT, text=True)



def old_source(name):
    if len(sys.argv) > 1 and sys.argv[1] == "--baseline-directory":
        return (Path(sys.argv[2]) / name).read_text()
    return subprocess.check_output(
        ["git", "show", BASE + ":src/" + name], cwd=ROOT, text=True)


def source(name, old=False):
    return old_source(name) if old else (ROOT / name).read_text()


def isolated(name, wanted, *, old=False, previous=False, extra=None):
    """Compile actual reviewed functions/constants without importing providers."""
    tree = ast.parse(prior_source(name) if previous else source(name, old))
    if name == "personality_analysis.py" and "build_messages" in wanted:
        wanted = set(wanted) | {"compact_philosopher_payload"}
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in wanted for target in node.targets
        ):
            body.append(node)
    namespace = dict(json=json, hashlib=hashlib, math=math, re=re,
                     CONTEXT_RULE=ctx.CONTEXT_RULE, ANALYSIS_CONTEXT_RULE=ctx.ANALYSIS_CONTEXT_RULE,
                     quote_allowed=ctx.quote_allowed,
                     KEY=ctx.KEY)
    namespace.update(extra or {})
    exec(compile(ast.Module(body=body, type_ignores=[]), name, "exec"), namespace)
    return namespace


class FakeTokenizer:
    """Deterministic token/character offset fixture (no downloaded model)."""
    def __call__(self, text, **kwargs):
        matches = list(re.finditer(r"\S+", text))
        return {"input_ids": list(range(len(matches))),
                "offset_mapping": [m.span() for m in matches]}
    def encode(self, text, **kwargs):
        return self(text)["input_ids"]


def fixture(mode="guided"):
    turns = [
        {"sequence": 1, "role": "guide", "source": "curated",
         "content": "What is stopping you from focusing on one thing?"},
        {"sequence": 2, "role": "user", "source": "user",
         "content": "Those negative things."},
        {"sequence": 3, "role": "guide",
         "source": "generated" if mode == "conversational" else "curated",
         "content": "Are you afraid of abandonment?"},
        {"sequence": 4, "role": "user", "source": "user",
         "content": "No, not that. I need a quiet space."},
        {"sequence": 5, "role": "guide", "source": "curated",
         "content": "Unanswered future question about ambition."},
    ]
    human = "\n\n".join(t["content"] for t in turns if t["role"] == "user")
    transcript = {"turns": turns, "mode": mode, "digest": ctx.digest(turns)}
    searchable = "Journal entry dated 2026-12-25.\n\nReflection\n\n" + human
    tokenizer = FakeTokenizer()
    n = len(tokenizer.encode(ctx.normalize(searchable)))
    chunks = [{"chunk_index": 0, "text": "fixture decoded text",
               "token_start": 0, "token_end": n}]
    planned, marker = ctx.build_chunks(searchable, human, transcript, chunks, tokenizer)
    context = ctx.context_for_chunk(marker, transcript, 0, planned[0]["text"])
    return turns, human, transcript, planned[0], marker, context


class Offline(unittest.TestCase):
    def test_context_is_not_indexed(self):
        _, _, _, chunk, marker, context = fixture()
        self.assertIn("Those negative things.", chunk["text"])
        self.assertNotIn("stopping you", chunk["text"])
        self.assertNotIn("abandonment", json.dumps(marker))
        self.assertIn("stopping you", json.dumps(context))
        self.assertNotIn("Unanswered future", json.dumps(context))

    def test_guided_question_and_answer_pairs(self):
        _, _, _, _, _, context = fixture()
        self.assertEqual([row["answer_sequence"] for row in context["human_evidence"]], [2, 4])
        self.assertEqual([row["sequence"] for row in context["dialogue_context"]], [1, 3])
        self.assertTrue(ctx.quote_allowed("Those negative things.", context))
        self.assertTrue(ctx.quote_allowed("I need a quiet space.", context))
        self.assertFalse(ctx.quote_allowed("Are you afraid of abandonment?", context))
        self.assertFalse(ctx.quote_allowed("Reflection", context))
        self.assertFalse(ctx.quote_allowed("things. No, not that.", context))

    def test_conversation_keeps_previous_turns_only_as_context(self):
        _, _, _, _, _, context = fixture("conversational")
        self.assertEqual([row["sequence"] for row in context["dialogue_context"]], [1, 2, 3])
        self.assertFalse(ctx.quote_allowed("Are you afraid of abandonment?", context))

    def test_exact_window_mapping_and_overlap(self):
        _, human, transcript, _, _, _ = fixture()
        tokenizer = FakeTokenizer()
        original = ctx.normalize("Journal entry. " + human)
        n = len(tokenizer.encode(original))
        windows = [{"chunk_index": i, "token_start": start, "token_end": min(n, start+5),
                    "text": "decoded"} for i, start in enumerate(range(0, n, 4))]
        planned, marker = ctx.build_chunks(original, human, transcript, windows, tokenizer)
        self.assertEqual(len(planned), len(windows))
        for c, w in zip(planned, windows):
            self.assertEqual((c["token_start"], c["token_end"]), (w["token_start"], w["token_end"]))
            context = ctx.context_for_chunk(marker, transcript, c["chunk_index"], c["text"])
            for row in context["human_evidence"]:
                self.assertIn(row["text"], c["text"])
        self.assertNotIn("stopping you", " ".join(c["text"] for c in planned))

    def test_edited_journal_rejected(self):
        _, human, transcript, chunk, _, _ = fixture()
        with self.assertRaises(ValueError):
            ctx.build_chunks(chunk["text"], human + " altered", transcript, [chunk], FakeTokenizer())

    def test_changed_transcript_rejected(self):
        turns, _, transcript, chunk, marker, _ = fixture()
        turns[0]["content"] = "Changed guide."
        transcript["digest"] = ctx.digest(turns)
        with self.assertRaises(PermissionError):
            ctx.context_for_chunk(marker, transcript, 0, chunk["text"])

    def test_guide_cannot_become_evidence_by_span(self):
        _, _, transcript, chunk, marker, _ = fixture()
        marker["chunks"]["0"][0]["sequence"] = 1
        with self.assertRaises(ValueError):
            ctx.context_for_chunk(marker, transcript, 0, chunk["text"])

    def test_transcript_strict_authorship(self):
        turns, human, _, _, _, _ = fixture()
        turns[0]["role"] = "user"
        with self.assertRaises(ValueError):
            ctx._validate_turns(turns, human)

    def test_ordinary_attachment_no_db_reads(self):
        class NeverCursor:
            def execute(self, *args):
                raise AssertionError("ordinary memory attempted extra contextual read")
        memories = [{"id": "ordinary", "metadata": {"origin": "written_journal"}}]
        self.assertIs(ctx.attach_memory_contexts(NeverCursor(), "p", "u", memories), memories)

    def test_bulk_context_ownership_privacy_and_sealing(self):
        turns, human, _, _, _, _ = fixture()
        row = {"id": "entry", "content": human, "status": "published",
               "allow_ai_processing": True, "philosopher_journal": "book",
               "state": "sealed", "mode": "guided"}
        class Cursor:
            def __init__(self, record):
                self.record, self.calls = record, []
            def execute(self, sql, args):
                self.calls.append((sql, args))
            def fetchall(self):
                if len(self.calls) == 1:
                    return [self.record] if self.record else []
                return [dict(t, entry_id="entry") for t in turns]
        cur = Cursor(row)
        data = ctx.load_transcript(cur, "p", "u", "entry")
        self.assertEqual(data["turns"], turns)
        self.assertEqual(cur.calls[0][1], (["entry"], "p", "u"))
        for bad in (None, dict(row, allow_ai_processing=False),
                    dict(row, state="open"), dict(row, status="draft")):
            cur = Cursor(bad)
            with self.assertRaises(PermissionError):
                ctx.load_transcript(cur, "p", "u", "entry")
            self.assertEqual(len(cur.calls), 1)

    def test_ordinary_personality_request_and_hash_exact(self):
        wanted = {"SYSTEM_PROMPT", "ANALYSIS_VERSION", "BATCH_SIZE", "source_payload",
                  "source_hash", "build_messages", "normalize_text", "validate_text",
                  "validate_excerpt"}
        extra = {"FRAMEWORK_VERSION": 1, "TRAITS": ["fixture"],
                 "FORMULATION_AREAS": ["fixture"]}
        before = isolated("personality_analysis.py", wanted, old=True, extra=extra)
        after = isolated("personality_analysis.py", wanted, extra=extra)
        ordinary = {"id": "memory", "memory_text": "A person values quiet.",
                    "source_excerpt": "values quiet", "original_passage": "I value quiet.",
                    "category": "belief", "interpretation_type": "explicit"}
        for n in range(1, 5):
            memories = [dict(ordinary, id=str(i)) for i in range(n)]
            self.assertEqual(before["build_messages"](memories), after["build_messages"](memories))
            for m in memories:
                self.assertEqual(before["source_hash"](m), after["source_hash"](m))
                self.assertEqual(before["validate_excerpt"]("I value quiet.", m),
                                 after["validate_excerpt"]("I value quiet.", m))
        _, _, _, _, _, context = fixture()
        philosopher = dict(ordinary, philosopher_learning_context=context)
        self.assertNotEqual(before["source_hash"](ordinary), after["source_hash"](philosopher))
        prompts = after["build_messages"]([philosopher])
        self.assertIn("stopping you", prompts[1]["content"])
        self.assertEqual(after["validate_excerpt"]("Those negative things.", philosopher),
                         "Those negative things.")
        for invalid in ("Are you afraid of abandonment?", "A person values quiet.",
                        "Reflection"):
            with self.assertRaises(ValueError):
                after["validate_excerpt"](invalid, philosopher)

    def test_ordinary_legacy_psychology_prompt_exact(self):
        wanted = {"BATCH_SIZE", "build_analysis_prompt", "SYSTEM_PROMPT"}
        extra = {"FRAMEWORK_VERSION": 1, "DIMENSIONS": {},
                 "EVIDENCE_TYPES": ["ai_inference"], "TEMPORAL_TYPES": []}
        a = isolated("psychological_analysis.py", wanted, old=True, extra=extra)
        b = isolated("psychological_analysis.py", wanted, extra=extra)
        m = {"id": "id", "memory_text": "Quiet.", "category": "belief"}
        self.assertEqual(a["SYSTEM_PROMPT"], b["SYSTEM_PROMPT"])
        self.assertEqual(a["build_analysis_prompt"]([m]), b["build_analysis_prompt"]([m]))
        _, _, _, _, _, context = fixture()
        self.assertIn("stopping you", b["build_analysis_prompt"](
            [dict(m, philosopher_learning_context=context)]))

    def test_legacy_psychology_accepts_only_human_quotes_for_contextual_sources(self):
        wanted = {"normalize_text", "validate_observations", "MAX_CHARACTERISTICS_PER_MEMORY"}
        extra = {"DIMENSIONS": {"values": {}}, "EVIDENCE_TYPES": ["ai_inference"],
                 "TEMPORAL_TYPES": ["temporary_state"], "WEIGHT_FACTORS": [],
                 "calculate_identity_weight": lambda factors: 0}
        check = isolated("psychological_analysis.py", wanted, extra=extra)
        _, _, _, _, _, context = fixture()
        memory = {"id": "memory", "memory_text": "The owner needs quiet.",
                  "interpretation_type": "explicit", "philosopher_learning_context": context}
        observation = {"memory_id": "memory", "dimension": "values",
                       "characteristic_key": "quiet_space", "label": "Quiet space",
                       "interpretation": "Reports a need for quiet.",
                       "source_excerpt": "I need a quiet space.", "evidence_type": "ai_inference",
                       "direction": "contextual", "temporal_type": "temporary_state",
                       "weight_factors": {}}
        result = check["validate_observations"]({"observations": [observation]}, [memory])
        self.assertEqual(len(result["observations"]), 1)
        for excerpt in ("Are you afraid of abandonment?", "The owner needs quiet."):
            result = check["validate_observations"](
                {"observations": [dict(observation, source_excerpt=excerpt)]}, [memory])
            self.assertFalse(result["observations"])
            self.assertTrue(result["rejected"])

    def test_metadata_context_is_not_itself_evidence(self):
        _, _, _, chunk, _, context = fixture()
        # The original validator plus source-specific gate prevents a title,
        # question, model interpretation or cross-answer text becoming evidence.
        check = isolated("memory_extraction.py", {"validate_memory", "normalize_text", "CATEGORIES"})
        m = {"category": "reflection", "interpretation_type": "explicit",
             "memory_text": "The person reports negative things impede focus."}
        for excerpt, expected in (("Those negative things.", True),
                                  ("Reflection", False),
                                  ("Are you afraid of abandonment?", False)):
            item = check["validate_memory"](dict(m, source_excerpt=excerpt), chunk["text"])
            self.assertEqual(bool(item and ctx.quote_allowed(item["source_excerpt"], context)), expected)

    def test_context_cost_bound_fails_before_indexing(self):
        turns, human, transcript, chunk, _, _ = fixture()
        turns[0]["content"] = "Question " * 3000
        transcript["digest"] = ctx.digest(turns)
        with self.assertRaises(ValueError):
            ctx.build_chunks(chunk["text"], human, transcript, [chunk], FakeTokenizer())

    def test_provider_requests_and_call_count(self):
        requests = []
        def create(**kwargs):
            requests.append(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content='{"memories":[]}'))])
        fake = types.SimpleNamespace(chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=create)))
        extra = {"_get_client": lambda: fake, "DEFAULT_MODEL": "fixture-grok",
                 "extract_json": lambda s: json.loads(s)["memories"]}
        before = isolated("memory_extraction.py", {"extract_from_chunk"}, old=True, extra=extra)
        after = isolated("memory_extraction.py", {"extract_from_chunk"}, extra=extra)
        ordinary = {"chunk_index": 0, "chunk_text": "I enjoy reading."}
        before["extract_from_chunk"](ordinary, "Account holder")
        after["extract_from_chunk"](ordinary, "Account holder")
        self.assertEqual(requests[0], requests[1])
        _, _, _, chunk, _, context = fixture()
        ch = dict(chunk, chunk_text=chunk["text"], philosopher_learning_context=context)
        after["extract_from_chunk"](ch, "Account holder")
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[2]["model"], requests[0]["model"])
        self.assertEqual(requests[2]["max_tokens"], requests[0]["max_tokens"])
        self.assertIn("stopping you", requests[2]["messages"][1]["content"])
        self.assertIn(ctx.CONTEXT_RULE, requests[2]["messages"][0]["content"])
        after["extract_from_chunk"](dict(ch, philosopher_learning_context={
            "human_evidence": [], "dialogue_context": []}), "Account holder")
        self.assertEqual(len(requests), 3)

    def test_narrow_scope_other_functions_unchanged(self):
        allowed = {
            "journal_indexing.py": {"index_journal_entry"},
            "memory_extraction.py": {"extract_from_chunk", "verify_extraction_source",
                                     "save_proposals", "extract_document_memories"},
            "personality_storage.py": {"load_authorized_sources"},
            "personality_analysis.py": {"source_payload", "build_messages", "validate_excerpt"},
            "psychological_processing.py": {"load_pending", "request_analysis", "save_batch"},
            "psychological_analysis.py": {"build_analysis_prompt", "validate_observations"},
        }
        for name, changed in allowed.items():
            def functions(old):
                return {n.name: ast.dump(n, include_attributes=False)
                        for n in ast.parse(source(name, old)).body
                        if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            a, b = functions(True), functions(False)
            added = {"compact_philosopher_payload"} if name == "personality_analysis.py" else set()
            self.assertEqual(set(b) - set(a), added)
            self.assertFalse(set(a) - set(b))
            self.assertEqual({k for k in a if a[k] != b[k]}, changed)


    def test_rule_is_prompt_only_and_preserves_prior_context_bytes(self):
        old_ctx = types.ModuleType("prior_philosopher_context")
        exec(compile(prior_source("philosopher_learning_context.py"),
                     "prior_philosopher_context.py", "exec"), old_ctx.__dict__)
        self.assertEqual(ctx.CONTEXT_RULE, old_ctx.CONTEXT_RULE)
        self.assertEqual(ctx.KEY, old_ctx.KEY)
        for mode in ("guided", "conversational"):
            _, _, transcript, chunk, marker, context = fixture(mode)
            prior = old_ctx.context_for_chunk(marker, transcript, 0, chunk["text"])
            self.assertEqual(json.dumps(context, sort_keys=True),
                             json.dumps(prior, sort_keys=True))
        self.assertIn("A question alone", ctx.ANALYSIS_CONTEXT_RULE)
        self.assertNotIn("A question alone", ctx.CONTEXT_RULE)

    def test_existing_personality_source_hashes_remain_exact(self):
        wanted = {"SYSTEM_PROMPT", "ANALYSIS_VERSION", "BATCH_SIZE", "source_payload",
                  "source_hash", "build_messages"}
        extra = {"FRAMEWORK_VERSION": 1, "TRAITS": ["fixture"],
                 "FORMULATION_AREAS": ["fixture"]}
        before = isolated("personality_analysis.py", wanted, previous=True, extra=extra)
        after = isolated("personality_analysis.py", wanted, extra=extra)
        ordinary = {"id": "ordinary", "memory_text": "I value quiet.",
                    "source_excerpt": "I value quiet.", "original_passage": "I value quiet.",
                    "interpretation_type": "explicit", "category": "value"}
        old_ctx = types.ModuleType("prior_context_for_hash")
        exec(compile(prior_source("philosopher_learning_context.py"),
                     "prior_philosopher_context.py", "exec"), old_ctx.__dict__)
        old_memories, new_memories = [ordinary], [ordinary]
        for i, mode in enumerate(("guided", "conversational")):
            _, _, transcript, chunk, marker, context = fixture(mode)
            old_context = old_ctx.context_for_chunk(marker, transcript, 0, chunk["text"])
            m = dict(ordinary, id="philosopher"+str(i), original_passage=chunk["text"])
            old_memories.append(dict(m, philosopher_learning_context=old_context))
            new_memories.append(dict(m, philosopher_learning_context=context))
        for a, b in zip(old_memories, new_memories):
            self.assertEqual(before["source_payload"](a), after["source_payload"](b))
            self.assertEqual(before["source_hash"](a), after["source_hash"](b))
        self.assertEqual(before["build_messages"]([ordinary]),
                         after["build_messages"]([ordinary]))
        previous = before["build_messages"](old_memories)
        current = after["build_messages"](new_memories)
        self.assertEqual(previous[1:], current[1:])
        self.assertEqual(current[0]["content"],
                         previous[0]["content"] + ctx.ANALYSIS_CONTEXT_RULE[len(ctx.CONTEXT_RULE):])
        self.assertIn("Only for memories marked philosopher_learning_context:",
                      current[0]["content"])
        self.assertEqual(before["ANALYSIS_VERSION"], after["ANALYSIS_VERSION"])

    def test_evidence_intent_distinctions_and_guided_confirmation(self):
        rule = ctx.ANALYSIS_CONTEXT_RULE
        for phrase in ("A question alone", "not evidence that the user endorses",
                       "Do not infer a stable interest or trait merely from the topic",
                       "A pure inquiry such as 'What is courage?'",
                       "disclosure within or alongside a question",
                       "'I value loyalty; is it always wise?'",
                       "Preserve the user's negation, uncertainty",
                       "Hypothetical or imagined events and intentions",
                       "not reports of actual behavior",
                       "A brief guided answer", "clearly confirms or denies",
                       "return no proposed memories or trait/formulation/",
                       "When uncertain, omit the unsupported finding"):
            self.assertIn(phrase, rule)

    def test_mixed_human_questions_keep_original_evidence_and_guide_context(self):
        turns = [
            {"sequence":1,"role":"user","source":"user","content":"What is courage?"},
            {"sequence":2,"role":"guide","source":"generated","content":"Perhaps fear of abandonment drives you."},
            {"sequence":3,"role":"user","source":"user","content":"I value loyalty; is it always wise?"},
            {"sequence":4,"role":"guide","source":"generated","content":"Have you betrayed a friend?"},
            {"sequence":5,"role":"user","source":"user","content":"No. Imagine I had done so: what would you advise?"},
        ]
        human = "\n\n".join(t["content"] for t in turns if t["role"]=="user")
        transcript = {"turns":turns,"mode":"conversational","digest":ctx.digest(turns)}
        tokenizer = FakeTokenizer()
        searchable = "Journal entry. " + human
        planned, marker = ctx.build_chunks(searchable, human, transcript, [{
            "chunk_index":0,"text":"decoded","token_start":0,
            "token_end":len(tokenizer.encode(ctx.normalize(searchable))),
        }],tokenizer)
        context = ctx.context_for_chunk(marker, transcript, 0, planned[0]["text"])
        # Do not filter by punctuation: questions remain searchable and their
        # semantic interpretation is governed by the analysis prompt.
        self.assertEqual([e["text"] for e in context["human_evidence"]],
                         [t["content"] for t in turns if t["role"]=="user"])
        self.assertTrue(ctx.quote_allowed("I value loyalty", context))
        self.assertFalse(ctx.quote_allowed("fear of abandonment drives you", context))
        self.assertFalse(ctx.quote_allowed("Have you betrayed a friend?", context))
        self.assertIn("Imagine I had done so", planned[0]["text"])
        self.assertNotIn("fear of abandonment", planned[0]["text"])

    def test_extraction_requests_only_change_contextual_system_instructions(self):
        requests = []
        def create(**kwargs):
            requests.append(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content='{"memories":[]}'))])
        fake = types.SimpleNamespace(chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=create)))
        extra = {"_get_client": lambda: fake, "DEFAULT_MODEL": "fake-grok",
                 "extract_json": lambda s: json.loads(s)["memories"]}
        a = isolated("memory_extraction.py", {"extract_from_chunk"}, previous=True, extra=extra)
        b = isolated("memory_extraction.py", {"extract_from_chunk"}, extra=extra)
        _, _, _, chunk, _, context = fixture("conversational")
        ordinary = {"chunk_index": 0, "chunk_text": "I like the rain."}
        contextual = dict(chunk, chunk_text=chunk["text"], philosopher_learning_context=context)
        for source in (ordinary, contextual):
            a["extract_from_chunk"](source, "Fixture")
            b["extract_from_chunk"](source, "Fixture")
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[0], requests[1])
        previous, current = requests[2], requests[3]
        for key in previous:
            if key != "messages": self.assertEqual(previous[key], current[key])
        self.assertEqual(previous["messages"][1:], current["messages"][1:])
        self.assertEqual(current["messages"][0]["content"],
                         previous["messages"][0]["content"] + ctx.ANALYSIS_CONTEXT_RULE[len(ctx.CONTEXT_RULE):])

    def test_legacy_psychology_requests_only_change_contextual_system_instructions(self):
        requests = []
        def create(**kwargs):
            requests.append(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(finish_reason="stop",
                message=types.SimpleNamespace(content='{"observations":[]}'))])
        fake = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
        prompt = isolated("psychological_analysis.py", {"SYSTEM_PROMPT", "build_analysis_prompt", "BATCH_SIZE"},
                          extra={"FRAMEWORK_VERSION":1, "DIMENSIONS":{},
                                 "EVIDENCE_TYPES":["ai_inference"], "TEMPORAL_TYPES":[]})
        extra = {"_get_client": lambda: fake, "DEFAULT_MODEL":"fake-grok",
                 "SYSTEM_PROMPT":prompt["SYSTEM_PROMPT"],
                 "build_analysis_prompt":prompt["build_analysis_prompt"],
                 "validate_observations":lambda data,memories:{"observations":[],"rejected":[]}}
        a = isolated("psychological_processing.py", {"request_analysis"}, previous=True, extra=extra)
        b = isolated("psychological_processing.py", {"request_analysis"}, extra=extra)
        _,_,_,_,_,context = fixture("conversational")
        ordinary = {"id":"o","memory_text":"Quiet.","category":"belief"}
        contextual = dict(ordinary, id="p", philosopher_learning_context=context)
        for memories in ([ordinary], [ordinary, contextual]):
            a["request_analysis"](memories)
            b["request_analysis"](memories)
        self.assertEqual(len(requests),4)
        self.assertEqual(requests[0],requests[1])
        previous,current = requests[2],requests[3]
        self.assertEqual(previous["messages"][1:],current["messages"][1:])
        self.assertEqual(current["messages"][0]["content"],
                         previous["messages"][0]["content"] + ctx.ANALYSIS_CONTEXT_RULE[len(ctx.CONTEXT_RULE):])
        for key in previous:
            if key != "messages": self.assertEqual(previous[key],current[key])

    def test_only_prompt_wiring_differs_from_current_production_sources(self):
        self.assertEqual(source("psychological_processing.py").replace(
            "ANALYSIS_CONTEXT_RULE","CONTEXT_RULE"),
            prior_source("psychological_processing.py"))
        def extraction_body(text):
            return [ast.dump(n, include_attributes=False) for n in ast.parse(text).body
                    if not (isinstance(n, ast.FunctionDef) and
                            n.name in {"save_proposals", "extract_document_memories"})
                    and not (isinstance(n, ast.ImportFrom) and
                             n.module in {"contextlib", "philosopher_memory_dedup"})]
        self.assertEqual(extraction_body(source("memory_extraction.py").replace(
            "ANALYSIS_CONTEXT_RULE","CONTEXT_RULE")),
            extraction_body(prior_source("memory_extraction.py")))
        def analysis_body(text):
            return [ast.dump(n, include_attributes=False) for n in ast.parse(text).body
                    if not (isinstance(n, ast.FunctionDef) and
                            n.name in {"build_messages", "compact_philosopher_payload"})]
        self.assertEqual(analysis_body(source("personality_analysis.py").replace(
            "ANALYSIS_CONTEXT_RULE", "CONTEXT_RULE")),
            analysis_body(prior_source("personality_analysis.py")))
        # Adding a new constant must not touch existing provenance behavior.
        def body(text):
            return [ast.dump(n, include_attributes=False) for n in ast.parse(text).body
                    if not (isinstance(n, ast.Assign) and any(
                        isinstance(t,ast.Name) and t.id=="ANALYSIS_CONTEXT_RULE" for t in n.targets))]
        self.assertEqual(body(source("philosopher_learning_context.py")),
                         body(prior_source("philosopher_learning_context.py")))
        for name in ("journal_indexing.py","personality_storage.py",
                     "psychological_analysis.py","personality_unified_scoring.py",
                     "personality_unified_storage.py","personality_framework.py"):
            self.assertEqual(source(name),prior_source(name))




class SharedContext(unittest.TestCase):
    """Verify lossless request factoring using the real offline builder."""
    wanted = {"SYSTEM_PROMPT", "ANALYSIS_VERSION", "BATCH_SIZE",
              "source_payload", "source_hash", "build_messages",
              "validate_text", "validate_excerpt", "normalize_text"}
    env = {"FRAMEWORK_VERSION": 1, "TRAITS": ["fixture"],
           "FORMULATION_AREAS": ["fixture"],
           # The exact prior installed intent instructions, prior to compaction.
           "CONTEXT_RULE": ctx.ANALYSIS_CONTEXT_RULE}

    def setUp(self):
        self.before = isolated("personality_analysis.py", self.wanted,
                               previous=True, extra=self.env)
        self.after = isolated("personality_analysis.py", self.wanted, extra=self.env)

    def memory(self, ident, group="a", ordinary=False, short=False):
        _, _, _, chunk, _, context = fixture("conversational")
        if not short:
            context["dialogue_context"].append({
                "speaker": "guide", "sequence": 7, "text": ("Context " + group + " ") * 400})
        m = {"id": ident, "memory_text": "Memory " + ident,
             "source_excerpt": "No, not that. I need a quiet space.",
             "original_passage": chunk["text"], "category": "reflection",
             "interpretation_type": "explicit"}
        if not ordinary:
            m["philosopher_learning_context"] = context
        return m

    @staticmethod
    def unpack(messages):
        payload = json.loads(messages[1]["content"])
        shared = payload.pop("shared_philosopher_sources", {})
        for m in payload["memories"]:
            ref = m.pop("philosopher_context_ref", None)
            if ref is not None:
                if set(m) & set(shared[ref]):
                    raise AssertionError("Shared fields overwrite memory-specific input")
                m.update(shared[ref])
        return payload

    @staticmethod
    def size(messages):
        return sum(len(m["content"].encode("utf-8")) for m in messages)

    def test_lossless_two_shared_groups(self):
        memories = [self.memory("1", "a"), self.memory("2", "b"),
                    self.memory("3", "a"), self.memory("4", "b")]
        snapshot = copy.deepcopy(memories)
        before = self.before["build_messages"](memories)
        after = self.after["build_messages"](memories)
        self.assertEqual(self.unpack(before), self.unpack(after))
        payload = json.loads(after[1]["content"])
        self.assertEqual(len(payload["shared_philosopher_sources"]), 2)
        self.assertEqual([m["philosopher_context_ref"] for m in payload["memories"]],
                         ["source-1", "source-2", "source-1", "source-2"])
        self.assertLess(self.size(after), self.size(before))
        self.assertEqual(memories, snapshot)
        print("Shared fixture request bytes:", self.size(before), "->", self.size(after))

    def test_mixed_context_ordinary_memory_unchanged(self):
        memories = [self.memory("o", ordinary=True),
                    self.memory("a"), self.memory("b"), self.memory("c", "other")]
        before = self.before["build_messages"](memories)
        after = self.after["build_messages"](memories)
        old, new = json.loads(before[1]["content"]), json.loads(after[1]["content"])
        self.assertEqual(old["memories"][0], new["memories"][0])
        self.assertEqual(old["memories"][3], new["memories"][3])
        self.assertEqual(self.unpack(before), self.unpack(after))

    def test_no_shared_context_no_request_difference(self):
        for memories in (
            [self.memory("one")],
            [self.memory("a", "a"), self.memory("b", "b")],
            [self.memory("a", ordinary=True), self.memory("b", ordinary=True)],
        ):
            self.assertEqual(self.before["build_messages"](memories),
                             self.after["build_messages"](memories))

    def test_small_context_does_not_increase_request_bytes(self):
        # A legitimate short contextual source for which reference overhead exceeds savings.
        memories = [
            dict(id=str(i), memory_text="Yes", source_excerpt="Yes",
                 original_passage="Yes",
                 philosopher_learning_context={"human_evidence":[{"text":"Yes"}],
                                               "dialogue_context":[],"rules":"Human only."})
            for i in range(2)
        ]
        self.assertEqual(self.before["build_messages"](memories),
                         self.after["build_messages"](memories))

    def test_distinct_human_evidence_never_merged(self):
        memories = [self.memory("a"), self.memory("b")]
        memories[1]["philosopher_learning_context"]["human_evidence"][0]["text"] += " More."
        self.assertEqual(self.before["build_messages"](memories),
                         self.after["build_messages"](memories))

    def test_source_hashes_and_quotation_validation_unchanged(self):
        memories = [self.memory("a"), self.memory("b")]
        original = copy.deepcopy(memories)
        self.after["build_messages"](memories)
        for m in memories:
            self.assertEqual(self.before["source_hash"](m), self.after["source_hash"](m))
            self.assertEqual(self.after["validate_excerpt"]("No, not that.", m),
                             "No, not that.")
            with self.assertRaises(ValueError):
                self.after["validate_excerpt"]("Are you afraid of abandonment?", m)
        self.assertEqual(memories, original)

    def test_personality_provider_call_and_validation_input_unchanged(self):
        requests, checked = [], []
        def create(**kwargs):
            requests.append(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                finish_reason="stop", message=types.SimpleNamespace(content="fixture"))])
        def validate(response, memories):
            checked.append(copy.deepcopy(memories))
            return [], {}
        fake = types.SimpleNamespace(chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=create)))
        extra = dict(self.env, _get_client=lambda: fake, DEFAULT_MODEL="fixture-grok",
                     extract_usage=lambda response: {"total_tokens": 0},
                     extract_json=lambda content: {},
                     validate_partial_response=validate)
        wanted = self.wanted | {"analyze_memories", "MAX_OUTPUT_TOKENS"}
        before = isolated("personality_analysis.py", wanted, previous=True, extra=extra)
        after = isolated("personality_analysis.py", wanted, extra=extra)
        memories = [self.memory("a"), self.memory("b")]
        before["analyze_memories"](memories)
        after["analyze_memories"](memories)
        self.assertEqual(len(requests), 2)
        self.assertEqual(checked, [memories, memories])
        self.assertEqual({k:v for k,v in requests[0].items() if k != "messages"},
                         {k:v for k,v in requests[1].items() if k != "messages"})
        self.assertEqual(self.unpack(requests[0]["messages"]),
                         self.unpack(requests[1]["messages"]))
        self.assertLess(self.size(requests[1]["messages"]), self.size(requests[0]["messages"]))

    def test_exact_factoring_is_deterministic(self):
        memories = [self.memory("α"),self.memory("β")]
        a = self.after["build_messages"](memories)
        b = self.after["build_messages"](memories)
        self.assertEqual(a, b)
        self.assertIn("human-only quotation rules", a[0]["content"])
        self.assertIn("return every memory_id", a[0]["content"])
        self.assertEqual(self.unpack(a), self.unpack(self.before["build_messages"](memories)))




class SameAnswerDedup(unittest.TestCase):
    def item(self, excerpt, text="Wants to be a husband and father.", **kw):
        return dict({"memory_text": text, "source_excerpt": excerpt, "category": "preference",
                     "interpretation_type": "explicit", "event_date": None}, **kw)

    def chunk(self, cid, answer, sequence=14, **kw):
        return dict({"chunk_id": cid, "chunk_text": answer, "chunk_index": 0,
                     "philosopher_learning_context": {
                         "human_evidence": [{"answer_sequence": sequence, "text": answer}],
                         "dialogue_context": []}}, **kw)

    def fixture(self):
        a = "I want to be a husband and father one day but I dont really"
        b = a + " have a lot of confidence with women."
        return self.chunk("a", a), self.chunk("b", b), self.item(a), self.item(b)

    def test_same_answer_overlapping_chunks_select_fuller_quote(self):
        a, b, short, long = self.fixture()
        original = [(a, [short]), (b, [long])]
        snapshot = copy.deepcopy(original)
        self.assertEqual(dedup.deduplicate_batches(original), [(a, []), (b, [long])])
        self.assertEqual(dedup.deduplicate_batches(list(reversed(original))),
                         [(b, [long]), (a, [])])
        self.assertEqual(original, snapshot)

    def test_identical_claim_different_answer_not_removed(self):
        a, b, short, long = self.fixture()
        b["philosopher_learning_context"]["human_evidence"][0]["answer_sequence"] = 24
        rows = [(a, [short]), (b, [long])]
        self.assertEqual(dedup.deduplicate_batches(rows), rows)

    def test_distinct_claim_category_interpretation_or_date_not_removed(self):
        a, b, short, long = self.fixture()
        for change in ({"memory_text":"I lack dating confidence."},
                       {"category":"belief"}, {"interpretation_type":"inferred"},
                       {"event_date":"2026-12-25"}):
            rows = [(a,[short]), (b,[dict(long, **change)])]
            self.assertEqual(dedup.deduplicate_batches(rows), rows)

    def test_ambiguous_or_ineligible_quotes_never_prove_duplicate(self):
        a, b, short, long = self.fixture()
        for choice in (
            [{"answer_sequence":14,"text":b["chunk_text"]},
             {"answer_sequence":24,"text":b["chunk_text"]}],
            [{"answer_sequence":14,"text":"Unrelated human answer."}],
        ):
            b["philosopher_learning_context"]["human_evidence"]=choice
            rows=[(a,[short]),(b,[long])]
            self.assertEqual(dedup.deduplicate_batches(rows), rows)

    def test_disjoint_quotes_from_same_answer_not_removed(self):
        a = self.chunk("a", "I hope to have a family.")
        b = self.chunk("b", "I hope to get married.")
        rows=[(a,[self.item(a["chunk_text"])]),(b,[self.item(b["chunk_text"])])]
        self.assertEqual(dedup.deduplicate_batches(rows),rows)

    def test_retry_checks_same_document_and_never_rewrites_prior_record(self):
        a,b,short,long=self.fixture()
        saved = dict(long, source_chunk_id="b", chunk_index=1, chunk_text=b["chunk_text"],
                     metadata={"philosopher_evidence_v1":{}})
        class Cursor:
            def __init__(self): self.calls=[]
            def execute(self, sql, args): self.calls.append((sql,args))
            def fetchall(self): return [saved]
        cur=Cursor()
        with patch.object(dedup,"load_document_context",
                          return_value=b["philosopher_learning_context"]) as load:
            result=dedup.filter_saved_duplicates(cur,"p","owner","doc",a,[short],
                                                  a["philosopher_learning_context"])
            self.assertEqual(result,[])
            self.assertEqual(len(cur.calls),1)
            self.assertEqual(cur.calls[0][1],("p","doc"))
            self.assertIn("m.source_document_id = %s",cur.calls[0][0])
            self.assertTrue(cur.calls[0][0].strip().startswith("SELECT"))
            self.assertEqual(load.call_args.args[1:4],("p","owner",saved["metadata"]))
        # Different answers, even exact same words, remain eligible.
        b["philosopher_learning_context"]["human_evidence"][0]["answer_sequence"]=99
        with patch.object(dedup,"load_document_context",
                          return_value=b["philosopher_learning_context"]):
            self.assertEqual(dedup.filter_saved_duplicates(
                Cursor(),"p","owner","doc",a,[short],a["philosopher_learning_context"]),[short])

    def run_extraction(self, *, contextual, fail=False, previous=False, completed=()):
        a,b,short,long=self.fixture()
        chunks=[dict(a,chunk_index=0),dict(b,chunk_index=1)]
        if not contextual:
            chunks=[{k:v for k,v in c.items() if k!="philosopher_learning_context"} for c in chunks]
        calls=[]
        counter=[0]
        class Cursor:
            def __init__(self, conn): self.conn=conn; self.query=""
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self, sql, params):
                self.query=sql
                calls.append(("query", " ".join(sql.split()), params))
            def fetchone(self):
                return {"display_name":"Fixture"} if "display_name" in self.query else None
            def fetchall(self): return [{"chunk_id": cid} for cid in completed]
        class Connection:
            def __init__(self, ident): self.id=ident
            def cursor(self): return Cursor(self)
        @contextmanager
        def db():
            counter[0]+=1
            c=Connection(counter[0])
            yield c
        def provider(chunk, subject):
            calls.append(("provider",chunk["chunk_id"]))
            if fail and chunk["chunk_id"]=="b":
                raise RuntimeError("mocked later provider failure")
            return [short] if chunk["chunk_id"]=="a" else [long]
        def save(pid, oid, doc, chunk, valid, **kw):
            calls.append(("save",chunk["chunk_id"],copy.deepcopy(valid),
                          kw.get("connection").id if "connection" in kw else None))
            return len(valid)
        extra={"database_connection":db,"verify_access":lambda *a:None,
               "load_document_chunks":lambda *a: chunks,"verify_extraction_source":
               lambda c,p,o,d,ch:ch.get("philosopher_learning_context"),
               "extract_from_chunk":provider,"validate_memory":lambda m,s:m,
               "save_proposals":save,"deduplicate_batches":dedup.deduplicate_batches,
               "MAX_MEMORIES_PER_CHUNK":8,"EXTRACTION_VERSION":2}
        module=isolated("memory_extraction.py",{"extract_document_memories"},
                         previous=previous,extra=extra)
        with patch.dict(sys.modules,{"journal_privacy":types.SimpleNamespace(lock_profile=lambda *a:None)}):
            with patch("builtins.print"):
                if fail:
                    with self.assertRaisesRegex(RuntimeError,"mocked later provider failure"):
                        module["extract_document_memories"]("p","o","doc")
                    result=None
                else:
                    result=module["extract_document_memories"]("p","o","doc")
        return calls,result

    def test_save_ordinary_sql_and_consent_recheck(self):
        calls = []
        a,b,short,long=self.fixture()
        class Cursor:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def execute(self,sql,args): calls.append((" ".join(sql.split()),args))
            def fetchone(self):
                return {"profile_data":{"consent":{"has_consent":True,"allow_remote_processing":True}}}
            def fetchall(self): return []
        class Connection:
            def cursor(self): return Cursor()
        @contextmanager
        def db(): yield Connection()
        extras={"database_connection":db,"normalize_text":lambda x:x.casefold(),
                "uuid4":lambda:types.SimpleNamespace(hex="fixture-id"),
                "EXTRACTION_VERSION":2,"nullcontext":nullcontext,
                "verify_extraction_source":lambda *a:None,
                "filter_saved_duplicates":lambda *a:self.fail("ordinary dedup read")}
        old=isolated("memory_extraction.py",{"save_proposals"},previous=True,extra=extras)
        new=isolated("memory_extraction.py",{"save_proposals"},extra=extras)
        plain={k:v for k,v in a.items() if k!="philosopher_learning_context"}
        self.assertEqual(old["save_proposals"]("p","o","doc",plain,[short]),1)
        expected=list(calls)
        calls.clear()
        self.assertEqual(new["save_proposals"]("p","o","doc",plain,[short]),1)
        self.assertEqual(calls,expected)
        # A changed context blocks saving through the existing provenance check.
        calls.clear()
        with self.assertRaises(PermissionError):
            new["save_proposals"]("p","o","doc",a,[short])
        self.assertFalse(any(sql.startswith("INSERT") for sql,args in calls))

    def test_saved_contextual_duplicate_and_progress_transaction(self):
        calls=[]
        a,b,short,long=self.fixture()
        class Cursor:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def execute(self,sql,args): calls.append((" ".join(sql.split()),args))
            def fetchone(self):
                return {"profile_data":{"consent":{"has_consent":True,"allow_remote_processing":True}}}
            def fetchall(self): return []
        class Connection:
            def cursor(self): return Cursor()
        extras={"database_connection":lambda:self.fail("unexpected nested connection"),
                "normalize_text":lambda x:x.casefold(),"EXTRACTION_VERSION":2,
                "nullcontext":nullcontext,
                "verify_extraction_source":lambda *args:a["philosopher_learning_context"],
                "filter_saved_duplicates":lambda *args:[]}
        new=isolated("memory_extraction.py",{"save_proposals"},extra=extras)
        self.assertEqual(new["save_proposals"]("p","o","doc",a,[short],
                                                connection=Connection()),0)
        self.assertFalse(any("INSERT INTO structured_memories" in sql for sql,args in calls))
        self.assertTrue(any("INSERT INTO memory_extraction_progress" in sql for sql,args in calls))
    def test_normal_extraction_keeps_exact_call_order_and_results(self):
        self.assertEqual(self.run_extraction(contextual=False,previous=True),
                         self.run_extraction(contextual=False))

    def test_contextual_provider_call_count_and_atomic_save_scope(self):
        calls,result=self.run_extraction(contextual=True)
        self.assertEqual([c[1] for c in calls if c[0]=="provider"],["a","b"])
        saves=[c for c in calls if c[0]=="save"]
        self.assertEqual([len(c[2]) for c in saves],[0,1])
        self.assertIsNotNone(saves[0][3])
        self.assertEqual(saves[0][3],saves[1][3])
        self.assertEqual(result["memories_created"],1)

    def test_later_provider_failure_flushes_successful_batch_without_retry(self):
        calls,_=self.run_extraction(contextual=True, fail=True)
        self.assertEqual([c[1] for c in calls if c[0]=="provider"],["a","b"])
        saves=[c for c in calls if c[0]=="save"]
        self.assertEqual(len(saves),1)
        self.assertEqual(saves[0][1],"a")
        self.assertEqual(len(saves[0][2]),1)

    def test_completed_concurrent_chunk_excluded_before_dedup(self):
        calls,result=self.run_extraction(contextual=True,completed=("b",))
        saves=[c for c in calls if c[0]=="save"]
        self.assertEqual([c[1] for c in saves],["a"])
        self.assertEqual(len(saves[0][2]),1)
        self.assertEqual(result["memories_created"],1)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
