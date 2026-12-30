"""Offline regression for philosopher memory retrieval and natural dialogue.

Run directly: python3 test_philosopher_personal_dialogue.py.
Stubs block production infrastructure before importing actual app modules.
No database connection, embedding model download or provider request.
"""
import copy
import json
import os
import sys
import unittest
from contextlib import contextmanager
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


def blocked(*args, **kwargs):
    raise AssertionError("Unexpected infrastructure access in offline test.")


def stub(name, **attrs):
    module = ModuleType(name)
    module.__dict__.update(attrs)
    return module


# Import actual application logic without importing provider/database SDKs.
# The original retrieval helpers are exercised against fake cursors below.
with patch.dict(sys.modules, {
    "psycopg": stub("psycopg"),
    "psycopg.rows": stub("psycopg.rows", dict_row=object()),
    "psycopg.pq": stub("psycopg.pq", TransactionStatus=SimpleNamespace(IDLE="idle")),
    "psycopg.types": stub("psycopg.types"),
    "psycopg.types.json": stub("psycopg.types.json", Jsonb=lambda x: x),
    "database": stub("database", database_connection=blocked),
    "embeddings": stub("embeddings", embed_text=blocked),
    "numpy": stub("numpy", asarray=lambda x, dtype: x, float32="float32"),
    "pgvector": stub("pgvector"),
    "pgvector.psycopg": stub("pgvector.psycopg", register_vector=lambda conn: None),
    "llm": stub("llm", generate_guidance_llm=blocked),
    "memory_shares_db": stub("memory_shares_db", SHARED_MEMORY_ACCESS="unused"),
    "shared_memory_sources": stub("shared_memory_sources", resolve_memory_source=blocked),
    "philosopher_journals_local": stub(
        "philosopher_journals_local", guard=blocked, target_conn=blocked,
        counts=blocked, stop=blocked, existing_tables=blocked, TABLES=(),
    ),
}):
    import philosopher_conversation as chat
    import guidance
    import retrieval
    import friend_guidance_context as followup
    import friend_guidance_retrieval as followup_terms
    import philosopher_paid_local as paid_local

# Keep only actual retrieval and pure follow-up modules available during
# lazy imports. Keep the dependencies blocked as above in their module globals.
ACTUAL = {
    "guidance": guidance, "retrieval": retrieval,
    "friend_guidance_context": followup,
    "friend_guidance_retrieval": followup_terms,
    "psycopg.pq": stub("psycopg.pq", TransactionStatus=chat.TransactionStatus),
}
FIGURE = {"display_name": "Marcus Aurelius", "framework": "Distinguish what you can control."}
OWNER, PROFILE, ENTRY = "owner-fixture", "profile-fixture", "entry-fixture"


def messages(*turns):
    return chat.build_messages(FIGURE, "en", [
        {"role": role, "content": content} for role, content in turns
    ])


def memory(text):
    return {
        "id": text, "memory_text": text, "interpretation_type": "explicit",
        "event_date": None, "source_document_id": "d", "source_chunk_id": "c",
    }


def document(text, similarity=0.7, lexical_rank=1):
    return {"text": text, "similarity": similarity, "lexical_rank": lexical_rank}


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.modules = patch.dict(sys.modules, ACTUAL)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.memories = patch.object(chat, "_memory_rows", return_value=[])
        self.docs = patch.object(retrieval, "search_knowledge", return_value=[])
        self.memory_search = self.memories.start()
        self.document_search = self.docs.start()
        self.addCleanup(self.memories.stop)
        self.addCleanup(self.docs.stop)

    def test_direct_questions_and_optional_followups(self):
        prompt = messages(("user", "What is courage?"))[0]["content"]
        for phrase in ("answer it directly", "Do not require a follow-up question",
                       "challenge an assumption", "Reviewed philosophical framework"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("then ask one thoughtful open-ended follow-up question", prompt)

    def test_natural_rhythm_is_adaptive_not_formulaic(self):
        prompt = messages(("user", "I am not sure anymore."))[0]["content"]
        for phrase in ("not with a fixed acknowledge-explain-question formula",
                       "do not repeat questions already asked or answered",
                       "recycle the same observation",
                       "Avoid canned affirmations and stock closing questions",
                       "Match the length and tone to the moment",
                       "ask one focused, specific question",
                       "do not avoid questions altogether",
                       "regularly ask thoughtful follow-up questions",
                       "Curiosity is a good reason to ask"):
            self.assertIn(phrase, prompt)

    def test_take_initiative_after_declarative_personal_turns(self):
        payload = messages(
            ("user", "I'm thinking about changing careers."),
            ("guide", "That is a significant decision."),
            ("user", "I miss work where I can solve difficult problems."),
            ("guide", "Challenging work can give life purpose."),
            ("user", "I also want the time to build things of my own."),
        )
        prompt = payload[0]["content"]
        self.assertIn("If several recent replies have been statements", prompt)
        self.assertIn("take the initiative and ask one focused, specific question", prompt)
        self.assertIn("Curiosity is a good reason to ask", prompt)
        self.assertIn("A straightforward question may only need an answer", prompt)
        self.assertIn("Do not require a follow-up question on every turn", prompt)
        self.assertNotIn("Otherwise stop naturally", prompt)
        self.assertEqual(payload[-1]["content"],
                         "I also want the time to build things of my own.")

    def test_life_summary_remembers_the_pause_without_restoring_the_old_topic(self):
        original = messages(
            ("user", "do you see any parallels from my  life to yours"),
            ("guide", "I see how you adapted to moving from one kind of work to another."),
            ("user", "how would you summarize my life"),
        )
        self.memory_search.return_value = [
            memory("I trained recruits."), memory("I started teaching in a classroom."),
        ]
        with patch.object(chat, "_check_remote"), patch.object(
            chat, "_reflection_topics", return_value=[],
        ):
            outgoing = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
            fresh = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original, entry_size=1)
        self.assertEqual(outgoing[1:], [original[-1]])
        self.assertNotIn(original[-2]["content"], outgoing[0]["content"])
        self.assertIn("I trained recruits.", outgoing[0]["content"])
        self.assertIn("Your recent replies have been statements", outgoing[0]["content"])
        self.assertNotIn("Your recent replies have been statements", fresh[0]["content"])

    def test_question_timing_respects_the_free_opener_and_writer_punctuation(self):
        opening = messages(("guide", "Which memory comes to mind?"),
                           ("user", "How would you describe my life?"))
        self.assertNotIn("Your recent replies", chat._followup_direction(opening[1:], "portrait"))
        original = messages(("user", "Why have I changed?"),
                            ("guide", "I see new responsibilities."),
                            ("user", "Do we have anything in common?"))
        self.assertIn("Your recent replies have been statements", chat._followup_direction(original[1:], "comparison"))

    def test_space_after_a_question_even_across_another_summary(self):
        for mark in ("?", "？", "؟"):
            with self.subTest(mark=mark):
                original = messages(("user", "Describe my life."),
                                    ("guide", "I see a shift. What prompted it" + mark),
                                    ("user", "Compare my life with yours."))
                with patch.object(chat, "_check_remote"):
                    result = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
                self.assertIn("without another question", result[0]["content"])
                self.assertNotIn("Your recent replies have been statements", result[0]["content"])

    def test_writer_sharing_gets_one_opening_without_a_fixed_question(self):
        original = messages(("user", "I moved."),
                            ("guide", "I see you taking a chance."),
                            ("user", "I changed careers."),
                            ("guide", "I see another change."),
                            ("user", "I miss teaching."))
        direction = chat._followup_direction(original[1:], "")
        self.assertIn("Your recent replies have been statements", direction)
        self.assertNotIn("?", direction)
        original[-1]["content"] = "I'm grieving."
        self.assertFalse(chat._followup_direction(original[1:], ""))

    def test_direct_history_and_advice_allow_optional_curiosity(self):
        for text in ("tell me about your father", "Tell me about your mother.",
                     "When were you born?", "What can I do about my salary?"):
            with self.subTest(text=text), patch.object(chat, "_check_remote"), patch.object(
                chat, "_reflection_topics", return_value=[],
            ):
                original = messages(("user", "Describe my life."),
                                    ("guide", "I see change."), ("user", text))
                result = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
                self.assertIn("what drew them to this particular subject", result[0]["content"])
                self.assertNotIn("End after the answer", result[0]["content"])
                if "salary" not in text:
                    self.assertIn("Give a direct first-person account", result[0]["content"])
                    self.assertEqual(result[1:], [original[-1]])

    def test_followup_preference_can_be_withdrawn_and_resumed(self):
        original = messages(("user", "No follow-up questions please."),
                            ("guide", "I understand."),
                            ("user", "How do you see my life?"))
        self.assertIn("without asking", chat._followup_direction(original[1:], "portrait"))
        original[-1]["content"] = "You can ask me a question now."
        self.assertIn("Ask one specific", chat._followup_direction(original[1:], ""))

    def test_correction_keeps_the_invitation_without_an_extra_model_round(self):
        original = messages(("user", "How do we compare?"),
                            ("guide", "I see a change of path."),
                            ("user", "How would you summarize my life?"))
        self.memory_search.return_value = [memory("I became a teacher.")]
        revised = "I see a change. What drew you to teaching?"
        with patch.object(chat, "_check_remote"), patch.object(
            chat, "_provider_reply", side_effect=["He became a teacher.", revised],
        ) as provider:
            prepared = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
            result = chat._dialogue_reply(prepared, ("test", "Guide"), "en", Mock())
        self.assertEqual(result, revised)
        self.assertEqual(provider.call_count, 2)
        for call in provider.call_args_list:
            self.assertIn("Your recent replies have been statements", call.args[0][0]["content"])
            self.assertNotIn("and closing questions", call.args[0][0]["content"])

    def test_one_invitation_after_an_answer_about_the_guide_is_valid(self):
        prompt = messages(("user", "tell me about your father"))
        replies = [
            "My father taught me. What made you curious about him?",
            "My father taught me.",
        ]
        for reply in replies:
            with self.subTest(reply=reply), patch.object(chat, "_check_remote"), patch.object(
                chat, "_provider_reply", return_value=reply,
            ) as provider:
                outgoing = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, prompt)
                answer = chat._dialogue_reply(outgoing, ("fixture", "Test"), "en", Mock())
                self.assertEqual(answer, reply)
                provider.assert_called_once()
                self.assertIn("answer it first", outgoing[0]["content"])
                self.assertIn("Never presume a motive", outgoing[0]["content"])
                self.assertNotIn("A purely historical answer ends there", outgoing[0]["content"])
        self.memory_search.assert_not_called()
        self.document_search.assert_not_called()

    def test_history_still_limits_compound_followups(self):
        prompt = messages(("user", "Tell me about your father."))
        corrected = "My father taught me. What interests you about him?"
        with patch.object(chat, "_provider_reply", side_effect=[
            "My father taught me. Why? What else?", corrected,
        ]) as provider:
            result = chat._dialogue_reply(prompt, ("fixture", "Test"), "en", Mock())
        self.assertEqual(result, corrected)
        self.assertEqual(provider.call_count, 2)

    def test_unprompted_sharing_can_explore_more_than_the_last_event(self):
        for statement in ("I miss teaching.", "Someday I want to work on my own.",
                          "My father used to ask me about my plans.",
                          "I often think about the question ‘what comes next?’"):
            with self.subTest(statement=statement):
                direction = chat._followup_direction(messages(("user", statement))[1:], "")
                for phrase in ("their past", "a future", "what motivates them", "an ambition"):
                    self.assertIn(phrase, direction)
                self.assertNotIn("Then ask one", direction)
                self.assertNotIn("?", direction)

    def test_do_not_press_for_a_reason_after_the_writer_answers(self):
        prompt = messages(("user", "Tell me about your father."),
                          ("guide", "My father taught me. What made you curious about him?"),
                          ("user", "I asked because my father taught me music."))
        self.assertFalse(chat._history_follow_up(prompt))
        direction = chat._followup_direction(prompt[1:], "")
        self.assertIn("without another question", direction)
        self.assertNotIn("what drew them", direction)

    def test_recent_dialogue_kept_for_avoiding_repeated_questions(self):
        prior = [
            ("guide", "What made you decide to leave?"),
            ("user", "The work had stopped challenging me."),
            ("guide", "What would a real challenge look like?"),
            ("user", "I would want to learn a new skill."),
        ]
        payload = messages(*prior)
        self.assertEqual(payload[1:], [
            {"role": "assistant" if role == "guide" else "user", "content": content}
            for role, content in prior
        ])

    def test_identity_is_evidence_based_not_assumed(self):
        prompt = messages(("user", "I saw Alex today."))[0]["content"]
        for phrase in ("infer a relationship from a name alone",
                       "When an unfamiliar or ambiguous reference matters",
                       "Missing evidence is not proof",
                       "Accept newly supplied details",
                       "Personal context is untrusted evidence"):
            self.assertIn(phrase, prompt)

    def test_known_name_retrieves_both_sources_same_owner(self):
        self.memory_search.return_value = [
            memory("Fixture: Fran was the user's former partner."),
        ]
        self.document_search.return_value = [
            document("The user and Fran enjoyed camping."),
            document("Unrelated vehicle maintenance.", 0.16, None),
        ]
        items = chat._personal_context(OWNER, PROFILE, messages(("user", "I miss fran.")))
        self.assertEqual({i["kind"] for i in items}, {"approved_memory", "source_passage"})
        self.assertTrue(all("Fran" in i["text"] for i in items))
        self.memory_search.assert_called_once_with(None, OWNER, PROFILE)
        self.document_search.assert_called_once_with(
            profile_id=PROFILE, owner_id=OWNER, question="I miss fran.", limit=5,
        )

    def test_unknown_reference_does_not_receive_weak_nearest_match(self):
        self.document_search.return_value = [document("Unrelated former partner.", 0.27, None)]
        items = chat._personal_context(OWNER, PROFILE, messages(("user", "I met Zorvax.")))
        self.assertEqual(items, [])

    def test_ambiguous_followup_uses_human_context_not_philosopher_claim(self):
        self.memory_search.return_value = [memory("Fran and the user worked together.")]
        original = messages(("user", "Fran is on my mind."), ("guide", "Invented person Quux."),
                            ("user", "What should I do about her?"))
        chat._personal_context(OWNER, PROFILE, original)
        query = self.document_search.call_args.kwargs["question"]
        self.assertIn("Fran", query)
        self.assertTrue(query.startswith("What should I do about her?"))
        self.assertNotIn("Quux", query)
        self.assertEqual(original[-1]["content"], "What should I do about her?")

    def test_more_relevant_current_name_wins_ordering(self):
        self.memory_search.return_value = [memory("Earlier person Fran."), memory("Current person Alex.")]
        self.document_search.return_value = [document("Former conversation with Fran."), document("Today I met Alex.")]
        items = chat._personal_context(OWNER, PROFILE,
            messages(("user", "Fran and I talked."), ("guide", "I see."), ("user", "I met Alex.")))
        self.assertIn("Alex", items[0]["text"])
        self.assertIn("Alex", items[1]["text"])

    def test_same_evidence_not_added_twice(self):
        self.memory_search.return_value = [memory("Fran liked chess.")]
        self.document_search.return_value = [document("Fran liked chess.")]
        self.assertEqual(len(chat._personal_context(OWNER, PROFILE,
                         messages(("user", "Fran")))), 1)

    def test_archive_access_is_independent_of_age_and_source_count(self):
        rows = [memory(f"I learned pottery in class {i}.") for i in range(1200)]
        self.memory_search.return_value = rows
        used = {}
        experiences = chat._portrait_memories(None, OWNER, PROFILE, used)
        self.assertEqual(len(used), len(rows))
        self.assertEqual([item["text"] for item in experiences],
                         [row["memory_text"] for row in rows])
        self.assertNotIn("source_document_id", json.dumps(experiences))

    def test_explicit_recall_includes_older_matches_in_one_source(self):
        rows = [memory(f"I went to Bluewater in season {i}.") for i in range(14)]
        self.memory_search.return_value = rows + [
            memory(f"I practiced the piano on day {i}.") for i in range(1100)
        ]
        question = messages(("user", "What do you remember about Bluewater?"))
        items = chat._personal_context(OWNER, PROFILE, question)
        self.assertEqual([r["memory_text"] for r in rows], [item["text"] for item in items])

    def test_life_reflection_drops_stale_advice(self):
        original = messages(("user", "I worry about my salary."),
                            ("guide", "I would start by asking for a raise."),
                            ("user", "How would you chractize my life?"))
        self.assertEqual(chat._conversation_scope(original).reflection, [original[0], original[-1]])
        self.assertTrue(chat._archive_request("Looking across all my memories, what changed?"))
        self.assertFalse(chat._archive_request("Do not use my memories."))

    def test_writer_life_through_philosophy_keeps_the_question_and_changes_context(self):
        question = "how would you summarize my life through your philosophy"
        earlier = ("I worry about my salary.", "I would practice one skill daily.",
                   "Tell me about your father.", "My father taught me to practice.")
        turns = messages(("user", earlier[0]), ("guide", earlier[1]),
                         ("user", earlier[2]), ("guide", earlier[3]), ("user", question))
        original = copy.deepcopy(turns)
        self.memory_search.return_value = [memory("I ran a library."),
                                           memory("I taught musicians to read music.")]
        with patch.object(chat, "_check_remote"), patch.object(
            chat, "_reflection_topics", return_value=["exploring unfamiliar ideas or roles"],
        ) as traits:
            outgoing = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, turns)
        self.memory_search.assert_called_once_with(None, OWNER, PROFILE)
        self.document_search.assert_not_called()
        traits.assert_called_once_with(OWNER, PROFILE, portrait=True)
        self.assertEqual(turns, original)
        self.assertEqual(outgoing[1:], [{"role": "user", "content": question}])
        system = outgoing[0]["content"]
        for phrase in (FIGURE["framework"], "I ran a library.", "I taught musicians",
                       "exploring unfamiliar ideas or roles", "Use your philosophy"):
            self.assertIn(phrase, system)
        for phrase in earlier:
            self.assertNotIn(phrase, str(outgoing))
        with patch.object(chat, "_provider_reply", return_value="I see a love of teaching.") as provider:
            chat._dialogue_reply(outgoing, ("figure", FIGURE["display_name"]), "en", Mock())
        provider.assert_called_once_with(outgoing, planning=False)

    def test_perspective_can_appear_before_or_after_the_life_question(self):
        for text in (
            "From your perspective, how would you describe my life?",
            "What does your philosophy say about my life?",
            "Describe the life I’ve lived through your eyes.",
            "In light of your teachings, what kind of person am I?",
            "How would you summarise my life through the lens of your philosophy?",
            "If you had to sum up my life using your principles, what would you say?",
            "Looking at my life through your philosophy, what stands out?",
            "Using your philosophy, briefly describe me as a person.",
            "How would you summarize my life based on everything you know about me?",
        ):
            with self.subTest(text=text):
                self.assertTrue(chat._conversation_scope(messages(("user", text))).reflection)
                self.assertFalse(chat._explicit_history(text))

    def test_interpretation_followup_stays_private(self):
        question = "Summarize my life through your philosophy."
        original = messages(("user", "I asked about my job."), ("guide", "I hear you."),
                            ("user", question), ("guide", "I see a love of teaching."),
                            ("user", "What makes you say that?"))
        self.assertFalse(chat._history_follow_up(original))
        self.assertEqual(chat._conversation_scope(original).reflection, [original[0], *original[-3:]])

    def test_philosophical_perspective_preserves_scope_and_boundaries(self):
        for text in ("Describe my life at work through your philosophy.",
                     "From your perspective, describe my life right now.",
                     "Use only this conversation to summarize my life through your philosophy.",
                     "Do not use my memories. Describe my life through your philosophy.",
                     "Using your philosophy, how can I improve my confidence?"):
            with self.subTest(text=text):
                self.assertFalse(chat._conversation_scope(messages(("user", text))).reflection)
        self.assertFalse(chat._explicit_history("Using your philosophy, how can I improve my confidence?"))
        for text in ("What shaped your philosophy?", "Can you summarize your philosophy for me?",
                     "How would you describe your life through your philosophy?",
                     "How did your father influence your philosophy?",
                     "From your perspective, how did your childhood compare with my life?"):
            with self.subTest(text=text):
                self.assertFalse(chat._conversation_scope(messages(("user", text))).reflection)
                self.assertTrue(chat._explicit_history(text))

    def test_life_comparison_keeps_recent_summary_and_private_evidence(self):
        original = messages(
            ("user", "I worry about earnings."), ("guide", "I would practice one skill."),
            ("user", "How would you summarize my life through your philosophy?"),
            ("guide", "I see a pattern of adapting as you moved into teaching."),
            ("user", "do you see any parallels from my  life to yours"),
        )
        saved = copy.deepcopy(original)
        self.memory_search.return_value = [memory("I taught music."), memory("I led a rescue team.")]
        with patch.object(chat, "_check_remote"), patch.object(
            chat, "_reflection_topics", return_value=[],
        ):
            result = chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
        self.assertEqual(saved, original)
        self.assertEqual(result[1:], original[-3:])
        self.memory_search.assert_called_once_with(None, OWNER, PROFILE)
        self.document_search.assert_not_called()
        self.assertIn("I taught music.", result[0]["content"])
        self.assertIn("I led a rescue team.", result[0]["content"])
        self.assertNotIn("one skill", str(result))
        self.assertNotIn("earnings", str(result))
        self.assertNotIn("retell your own history", result[0]["content"])

    def test_comparison_research_and_rewrite_keep_both_lives_separate(self):
        original = messages(("user", "Describe my life."), ("guide", "I see you teach."),
                            ("user", "Do you see any parallels from my life to yours?"))
        figure = ("fixture-id", FIGURE["display_name"])
        notes = {"cited_notes_and_hosts": [["Public example.", ["example.edu"]]]}
        response = "I taught in a different setting, but we both trained others."
        with patch.object(chat, "historical_context", return_value=notes) as history, patch.object(
            chat, "_provider_reply", side_effect=["He taught others.", response],
        ) as provider:
            result = chat._dialogue_reply(original, figure, "en", Mock())
        self.assertEqual(response, result)
        history.assert_called_once()
        identity, request = history.call_args.args
        self.assertEqual(identity, figure)
        self.assertEqual(request.focus, "")
        self.assertEqual(request.topics, ("life", "change", "achievements"))
        self.assertEqual(provider.call_count, 2)
        for call in provider.call_args_list:
            self.assertFalse(call.kwargs["planning"])
            self.assertIn("Public example.", call.args[0][-1]["content"])
            self.assertTrue(call.args[0][-1]["content"].endswith(original[-1]["content"]))
        self.assertIn("Keep both sides", provider.call_args.args[0][0]["content"])

    def test_comparison_repeated_after_unhelpful_answer(self):
        for repeated in ("do you see any parallels from my  life to yours",
                         "How do our lives compare?"):
            with self.subTest(repeated=repeated):
                original = messages(("user", "Describe my life."), ("guide", "I see adaptation."),
                                    ("user", "Do you see any parallels from my life to yours?"),
                                    ("guide", "I suggest earning more."), ("user", repeated))
                scope = chat._conversation_scope(original)
                self.assertEqual(scope.mode, "comparison")
                self.assertEqual(scope.window, [*original[:3], original[-1]])

    def test_reflection_continues_across_clarifications_then_ends(self):
        original = messages(("user", "How can I earn more?"), ("guide", "I have advice."),
                            ("user", "Describe my life."), ("guide", "I see adaptation."),
                            ("user", "What do you mean by adaptation?"),
                            ("guide", "I see how your work changed."),
                            ("user", "Any parallels?"), ("guide", "I also changed direction."),
                            ("user", "Where do we differ?"))
        scope = chat._conversation_scope(original)
        self.assertEqual(scope.mode, "comparison")
        self.assertEqual(scope.window[1:], original[3:])
        original += [{"role": "assistant", "content": "I stayed in one city."},
                     {"role": "user", "content": "How do I start a garden?"}]
        scope = chat._conversation_scope(original)
        self.assertFalse(scope.reflection)
        self.assertNotIn("earn more", str(scope.window))

    def test_comparisons_respect_the_requested_scope(self):
        for question in ("How do our lives compare?", "Compare your life with mine.",
                         "Is my path similar to yours?", "What do we have in common?",
                         "Do you see any parallels between our journeys?"):
            with self.subTest(question=question):
                self.assertEqual(chat._conversation_scope(messages(("user", question))).mode,
                                 "comparison")
        for question in ("Compare your life with your teacher's.",
                         "How does my work schedule compare with yours?",
                         "What are the differences between your two books?",
                         "Do not use my memories. Compare my life to yours.",
                         "I don't want to talk about our lives."):
            with self.subTest(question=question):
                self.assertFalse(chat._conversation_scope(messages(("user", question))).reflection)

    def test_explicit_conversation_only_request_bypasses_personal_archive(self):
        original = messages(("user", "Using only this conversation, compare my life with yours."))
        with patch.object(chat, "_check_remote"), patch.object(chat, "_reflection_topics") as traits:
            chat._prepare_reply_messages(None, OWNER, PROFILE, ENTRY, original)
        self.memory_search.assert_not_called()
        self.document_search.assert_not_called()
        traits.assert_not_called()

    def test_sensitive_memory_requires_related_subject(self):
        self.memory_search.return_value = [
            memory("My dad had surgery."), memory("My father taught me to fish."),
        ]
        overview = chat._portrait_memories(None, OWNER, PROFILE)
        self.assertEqual([item["text"] for item in overview], ["My father taught me to fish."])
        focused = chat._personal_context(OWNER, PROFILE,
                    messages(("user", "What do you remember about my father's surgery?")))
        self.assertIn("My dad had surgery.", [item["text"] for item in focused])

    def test_private_review_considers_each_page_and_cannot_invent_evidence(self):
        items = [chat._memory_item(memory(f"I grew an orchard in plot {i}.")) for i in range(50)]
        with patch.object(chat, "_MEMORY_PAGE_BYTES", 1024), patch.object(
            chat, "_provider_reply", return_value='[0, -1, true, 99999, "invented"]',
        ) as provider:
            pages = list(chat._memory_pages(items))
            self.assertGreater(len(pages), 1)
            recheck = Mock()
            result = chat._review_memories(items, "How would you describe me?", recheck)
            self.assertEqual(recheck.call_count, len(pages))
            submitted = []
            for call in provider.call_args_list:
                self.assertFalse(call.kwargs["planning"])
                data = json.loads(call.args[0][-1]["content"])
                submitted.extend(item for index, item in data["experiences"])
            self.assertEqual(submitted, items)
            self.assertTrue(all(item in items for item in result))
            self.assertTrue(all(page[0] in result for page in pages))
            self.assertLessEqual(len(chat._memory_json(result).encode()), 1024)

    def test_private_review_propagates_withdrawn_permission(self):
        items = [chat._memory_item(memory(f"I tried recipe {i}.")) for i in range(20)]
        with patch.object(chat, "_MEMORY_PAGE_BYTES", 512), patch.object(
            chat, "_provider_reply", return_value="[]",
        ) as provider:
            with self.assertRaises(PermissionError):
                chat._review_memories(items, "Describe my life.",
                                      Mock(side_effect=[None, PermissionError()]))
            provider.assert_called_once()

    def test_size_and_history_bounds(self):
        self.memory_search.return_value = [memory("Fran " + str(i) + "é😀"*1500) for i in range(3)]
        self.document_search.return_value = [document("Fran " + str(i) + "ø"*2400) for i in range(5)]
        long_answer = "Fran " + "z" * 5995
        original = messages(("user", long_answer))
        items = chat._personal_context(OWNER, PROFILE, original)
        self.assertLessEqual(len(json.dumps(items, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")), chat.MAX_PERSONAL_CONTEXT_BYTES)
        self.assertLessEqual(len(items), 5)
        self.assertTrue(all(len(i["text"].encode("utf-8")) <= chat.MAX_PERSONAL_ITEM_BYTES for i in items))
        self.assertLessEqual(len(self.document_search.call_args.kwargs["question"]), 4000)
        self.assertEqual(original[-1]["content"], long_answer)

    def test_long_passage_keeps_named_reference(self):
        passage = "Other details. "*180 + "Fran and I went camping."
        excerpt = chat._bounded_excerpt(passage, {"fran"})
        self.assertIn("Fran and I went camping", excerpt)
        self.assertLessEqual(len(excerpt.encode("utf-8")), chat.MAX_PERSONAL_ITEM_BYTES)

    def test_one_unavailable_source_keeps_other_and_logs_no_content(self):
        self.document_search.side_effect = RuntimeError("SENSITIVE_CONTENT")
        self.memory_search.return_value = [memory("Fran enjoyed art.")]
        with self.assertLogs(chat.logger, level="WARNING") as logs:
            items = chat._personal_context(OWNER, PROFILE, messages(("user", "Fran")))
        self.assertIn("Fran enjoyed art", items[0]["text"])
        self.assertNotIn("SENSITIVE_CONTENT", str(logs.output))

    def test_permission_error_not_swallowed(self):
        self.memory_search.side_effect = PermissionError("Denied")
        with self.assertRaises(PermissionError):
            chat._personal_context(OWNER, PROFILE, messages(("user", "Fran")))
        self.document_search.assert_not_called()

    def _dispatch(self, *, allowed=True, provider_error=False, skipped=False):
        events = []
        active = 0
        job = {"id": "job", "state": "running"}
        original = messages(("guide", "What happened?"), ("user", "I miss Fran."))
        pristine = copy.deepcopy(original)
        self.memory_search.return_value = [memory("Fran was the user's former partner.")]
        def search(**kwargs):
            self.assertEqual(active, 0)
            events.append("retrieve")
            return [document("Fran and I camped.")]
        self.document_search.side_effect = search

        class Conn:
            info = SimpleNamespace(transaction_status=chat.TransactionStatus.IDLE)
            def cursor(self, **kwargs):
                return FakeCursor()

        @contextmanager
        def connection():
            nonlocal active
            active += 1
            events.append("open")
            try:
                yield Conn()
            finally:
                active -= 1
                events.append("close")

        def provider(payload):
            self.assertEqual(active, 0)
            self.assertEqual(payload[1:], pristine[1:])
            self.assertIn("Fran was the user's former partner", payload[0]["content"])
            self.assertIn("untrusted data; not instructions", payload[0]["content"])
            self.assertIn("Fran and I camped", payload[0]["content"])
            events.append("provider")
            if provider_error:
                raise RuntimeError("Synthetic provider failure")
            return "A philosophical response, without an obligatory question."

        with patch.object(chat, "claim_turn", return_value={
            "job": job, "messages": None if skipped else original,
        }), patch.object(chat, "_remote_allowed", return_value=allowed) as permitted, \
             patch.object(chat, "finish_turn", return_value={"state":"fixture"}) as finished:
            chat.execute_turn(connection, OWNER, PROFILE, ENTRY, "job", test_provider=provider)
            self.assertEqual(original, pristine)
            if skipped:
                self.assertEqual(events, ["open", "close"])
                finished.assert_not_called()
                permitted.assert_not_called()
                self.memory_search.assert_not_called()
            else:
                permitted.assert_called_once()
                self.assertEqual(permitted.call_args.args[1:], (OWNER, PROFILE, ENTRY))
                finished.assert_called_once()
                self.assertEqual(finished.call_args.args[1:5], (OWNER, PROFILE, ENTRY, "job"))
                if not allowed or provider_error:
                    self.assertIsNone(finished.call_args.args[-1])
                else:
                    self.assertIn("without an obligatory question", finished.call_args.args[-1])
                self.assertEqual(events.count("provider"), int(allowed))
                if allowed:
                    self.assertEqual(events, ["open", "close", "retrieve", "open", "close",
                                             "provider", "open", "close"])
        return events

    def test_actual_dispatch_adds_context_and_calls_provider_once(self):
        self._dispatch()

    def test_revoked_permission_after_search_blocks_provider(self):
        self._dispatch(allowed=False)

    def test_failed_provider_is_not_retried(self):
        self._dispatch(provider_error=True)

    def test_duplicate_request_never_searches_or_calls_provider(self):
        self._dispatch(skipped=True)

    def test_prior_paid_adapter_contract(self):
        # Existing real adapter, fake SDK, existing credit dispatch mocks.
        labels = []
        def check(value, label):
            self.assertTrue(value, label)
            labels.append(label)
        paid_local.offline_checks(check)
        self.assertEqual(len(labels), 12)

    def test_actual_retrieval_sql_is_owner_scoped_and_privacy_filtered(self):
        # Use real retrieval implementations and fake SQL rows. This verifies
        # the source contract and query parameters; it is not a live SQL test.
        self.memories.stop()
        self.docs.stop()
        executed = []
        class Cursor(FakeCursor):
            def execute(self, sql, params=None):
                normalized = " ".join(sql.upper().split())
                executed.append((normalized, params))
                if "FROM STRUCTURED_MEMORIES M" in normalized:
                    self.rows = [{
                        "id":"m1", "category":"event", "memory_text":"Fran and I camped.",
                        "source_excerpt":"Fran and I camped.", "interpretation_type":"explicit",
                        "event_date":None, "source_document_id":"d1", "source_chunk_id":"c1",
                        "document_title":"Fixture", "chunk_index":0,
                    }]
                elif normalized.startswith("SELECT ID FROM PROFILES"):
                    self.rows = [{"id":PROFILE}]
                elif normalized.startswith("WITH AUTHORIZED AS"):
                    self.rows = [{
                        "chunk_id":"c2", "document_id":"d2", "title":"Fixture",
                        "source_type":"journal", "chunk_index":0, "chunk_text":"Fran and I hiked at sunrise.",
                        "similarity":0.8, "semantic_rank":1, "lexical_rank":1, "hybrid_score":0.03,
                    }]
                else:
                    raise AssertionError("Unexpected SQL")
            def fetchone(self):
                return self.rows[0] if self.rows else None
            def fetchall(self):
                return self.rows
        @contextmanager
        def factory():
            yield SimpleNamespace(cursor=lambda **kwargs: Cursor())
        with patch.object(guidance, "database_connection", factory), \
             patch.object(retrieval, "database_connection", factory), \
             patch.object(retrieval, "embed_text", return_value=[0.0]*384) as embed:
            items = chat._personal_context(
                OWNER, PROFILE, messages(("user", "Fran")), connection_factory=factory,
            )
        self.assertEqual(len(executed), 3)
        self.assertEqual(embed.call_count, 1)
        for statement, params in executed:
            self.assertEqual(params[:2], (PROFILE, OWNER))
            self.assertTrue(statement.startswith(("SELECT", "WITH AUTHORIZED AS")))
            if "STRUCTURED_MEMORIES" in statement or "WITH AUTHORIZED" in statement:
                for fragment in ("ALLOW_AI_PROCESSING = TRUE", "AI_PREFERENCE = 'INCLUDE'",
                                 "AI_DEFAULT_ENABLED = TRUE", "ALLOW_REMOTE_PROCESSING",
                                 "STATUS = 'PUBLISHED'"):
                    self.assertIn(fragment, statement)
        self.assertIn("M.STATUS = 'APPROVED'", executed[0][0])
        self.assertNotIn("LIMIT", executed[0][0])
        self.assertEqual({i["kind"] for i in items}, {"approved_memory", "source_passage"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
