"""Offline regression: no database or provider requests; no model downloads."""
import ast
import hashlib
import json
import math
import re
import subprocess
import sys
import types
import unittest
from pathlib import Path

import philosopher_learning_context as ctx

ROOT = Path(__file__).resolve().parent
BASE = "6d2e9e2951b233a0b5015cd9827248609273f399"


def old_source(name):
    if len(sys.argv) > 1 and sys.argv[1] == "--baseline-directory":
        return (Path(sys.argv[2]) / name).read_text()
    return subprocess.check_output(
        ["git", "show", BASE + ":src/" + name], cwd=ROOT, text=True)


def source(name, old=False):
    return old_source(name) if old else (ROOT / name).read_text()


def isolated(name, wanted, *, old=False, extra=None):
    """Compile actual reviewed functions/constants without importing providers."""
    tree = ast.parse(source(name, old))
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in wanted for target in node.targets
        ):
            body.append(node)
    namespace = dict(json=json, hashlib=hashlib, math=math, re=re,
                     CONTEXT_RULE=ctx.CONTEXT_RULE, quote_allowed=ctx.quote_allowed,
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
            self.assertEqual(a.keys(), b.keys())
            self.assertEqual({k for k in a if a[k] != b[k]}, changed)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
