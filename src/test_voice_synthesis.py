"""Offline transport, authorization routing and accounting-boundary checks."""
from contextlib import contextmanager
import json
import os
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import voice_access as access
import voice_synthesis as synthesis
from voice_credits import ListenerCreditsExceeded
from voice_profiles import VoiceAllowanceExceeded


class DummyResponse:
    def __init__(self):
        self.headers = self

    def get_content_type(self):
        return "audio/mpeg"

    def read(self, _size):
        return b"fake mp3 payload"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class VoiceSynthesisTests(unittest.TestCase):
    CONFIG = {
        "LEGACY_VOICE_MODE": "restricted",
        "LEGACY_VOICE_OWNER_ID": "owner-a",
        "LEGACY_VOICE_PROFILE_ID": "profile-a",
        "ELEVENLABS_VOICE_ID": "existing-voice",
        "ELEVENLABS_API_KEY": "testing-only",
        "ELEVENLABS_MODEL_ID": "test-model",
    }

    def setUp(self):
        self.env = patch.dict(os.environ, self.CONFIG, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.conn = Mock()
        self.get_job = Mock(return_value={
            "status": "completed", "answer": "Server-stored answer."
        })

        @contextmanager
        def connect():
            yield self.conn

        self.connect = connect
        modules = patch.dict(sys.modules, {
            "database": SimpleNamespace(database_connection=connect),
            "guidance_jobs": SimpleNamespace(get_friend_guidance_job=self.get_job),
        })
        modules.start()
        self.addCleanup(modules.stop)

    @patch.object(synthesis, "reserve_voice_usage", return_value=("existing-voice", "Hello"))
    @patch.object(synthesis, "urlopen", return_value=DummyResponse())
    def test_existing_clone_uses_single_transport(self, provider, reserve):
        # Explicit administrative preview, not an HTTP playback route.
        result = synthesis.synthesize_profile_voice(
            "  Hello  ", "owner-a", "profile-a", connection_factory=self.connect,
            expected_voice_id="existing-voice"
        )
        self.assertEqual(result, b"fake mp3 payload")
        req = provider.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.elevenlabs.io/v1/text-to-speech/existing-voice")
        self.assertEqual(json.loads(req.data), {"model_id": "test-model", "text": "Hello"})
        self.assertEqual(provider.call_args.kwargs["timeout"], 60)
        self.conn.commit.assert_called_once()

    @patch.object(synthesis, "urlopen")
    def test_self_playback_cannot_use_listener_path(self, provider):
        with self.assertRaises(PermissionError):
            synthesis.synthesize_profile_voice(
                "Hello", "owner-a", "profile-a", listener_id="owner-a"
            )
        provider.assert_not_called()

    @patch.object(synthesis, "reserve_voice_usage")
    @patch.object(synthesis, "urlopen")
    def test_missing_provider_config_never_reserves(self, provider, reserve):
        del os.environ["ELEVENLABS_API_KEY"]
        with self.assertRaises(RuntimeError):
            synthesis.synthesize_profile_voice("Hello", "owner-a", "profile-a")
        reserve.assert_not_called()
        provider.assert_not_called()

    @patch.object(synthesis, "reserve_voice_usage")
    @patch.object(synthesis, "urlopen")
    def test_invalid_text_never_reserves(self, provider, reserve):
        with self.assertRaises(ValueError):
            synthesis.synthesize_profile_voice("   ", "owner-a", "profile-a")
        reserve.assert_not_called()
        provider.assert_not_called()

    def test_both_reservations_commit_and_release_before_provider(self):
        events = []

        class Conn:
            def commit(self): events.append("commit")
            def rollback(self): events.append("rollback")

        @contextmanager
        def connect():
            events.append("open")
            try:
                yield Conn()
            finally:
                events.append("close")

        def reserve(_conn, owner, profile, text, **kwargs):
            self.assertEqual((owner, profile, text), ("owner-a", "profile-a", "Hello"))
            self.assertEqual(kwargs["expected_voice_id"], "existing-voice")
            events.append("owner cap")
            return "existing-voice", text

        def listener(_conn, user, count):
            self.assertEqual((user, count), ("visitor-b", 5))
            events.append("listener debit")

        def provider(req, timeout):
            events.append("provider")
            self.assertTrue(req.full_url.endswith("/existing-voice"))
            return DummyResponse()

        with patch.object(synthesis, "reserve_voice_usage", side_effect=reserve), \
             patch.object(synthesis, "reserve_listener_credits", side_effect=listener), \
             patch.object(synthesis, "urlopen", side_effect=provider):
            result = synthesis.synthesize_profile_voice(
                "Hello", "owner-a", "profile-a", connection_factory=connect,
                expected_voice_id="existing-voice", listener_id="visitor-b"
            )
        self.assertEqual(result, b"fake mp3 payload")
        self.assertEqual(events, ["open", "owner cap", "listener debit", "commit", "close", "provider"])

    @patch.object(synthesis, "urlopen")
    @patch.object(synthesis, "reserve_listener_credits")
    def test_owner_cap_denial_never_debits_listener_or_calls_provider(self, listener, provider):
        for error in (PermissionError(), VoiceAllowanceExceeded()):
            with self.subTest(error=type(error)):
                with patch.object(synthesis, "reserve_voice_usage", side_effect=error):
                    with self.assertRaises(type(error)):
                        synthesis.synthesize_profile_voice(
                            "Hello", "owner-a", "profile-a", listener_id="visitor-b"
                        )
        listener.assert_not_called()
        provider.assert_not_called()
        self.conn.commit.assert_not_called()
        self.assertEqual(self.conn.rollback.call_count, 2)

    @patch.object(synthesis, "urlopen")
    @patch.object(synthesis, "reserve_voice_usage", return_value=("voice-a", "Hello"))
    @patch.object(synthesis, "reserve_listener_credits", side_effect=ListenerCreditsExceeded())
    def test_listener_denial_rolls_back_owner_reservation(self, listener, reserve, provider):
        with self.assertRaises(ListenerCreditsExceeded):
            synthesis.synthesize_profile_voice(
                "Hello", "owner-a", "profile-a", listener_id="visitor-b"
            )
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()
        provider.assert_not_called()

    @patch.object(synthesis, "urlopen")
    @patch.object(synthesis, "reserve_voice_usage", return_value=("voice-a", "Hello"))
    def test_failed_commit_never_calls_provider(self, reserve, provider):
        self.conn.commit.side_effect = RuntimeError("commit failed")
        with self.assertRaises(RuntimeError):
            synthesis.synthesize_profile_voice("Hello", "owner-a", "profile-a")
        self.conn.rollback.assert_called_once()
        provider.assert_not_called()

    @patch.object(synthesis, "synthesize_profile_voice")
    def test_unapproved_voice_or_self_denied_before_job_read(self, generate):
        for viewer, owner in (("visitor-b", "owner-other"), ("owner-a", "owner-a")):
            with self.assertRaises(PermissionError):
                access.play_friend_guidance(viewer, "profile-b", owner, "job-1")
        self.get_job.assert_not_called()
        generate.assert_not_called()

    @patch.object(synthesis, "synthesize_profile_voice")
    def test_unauthorized_missing_or_pending_job_does_not_generate(self, generate):
        for result in (None, {"status": "running", "answer": None}):
            self.get_job.return_value = result
            with self.assertRaises(PermissionError):
                access.play_friend_guidance("visitor-b", "profile-b", "owner-a", "job-1")
        self.get_job.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            access.play_friend_guidance("visitor-b", "profile-b", "owner-a", "job-1")
        generate.assert_not_called()

    @patch("voice_profiles.voice_binding_active", return_value=True)
    @patch("voice_credits.listener_credit_balance", return_value=100)
    @patch.object(synthesis, "synthesize_profile_voice", return_value=b"audio")
    def test_authorized_reply_uses_stored_text_and_visitors_credits(self, generate, balance, binding):
        self.assertEqual(access.play_friend_guidance("visitor-b", "profile-b", "owner-a", "job-1"),
                         (b"audio", 100))
        generate.assert_called_once_with(
            "Server-stored answer.", "owner-a", "profile-a",
            expected_voice_id="existing-voice", listener_id="visitor-b",
        )
        self.assertEqual(self.get_job.call_count, 2)
        balance.assert_called_once_with(self.conn, "visitor-b")

    @patch.object(synthesis, "synthesize_profile_voice", return_value=b"audio")
    def test_revocation_during_synthesis_prevents_audio_delivery(self, generate):
        self.get_job.side_effect = [
            {"status": "completed", "answer": "Server stored."},
            PermissionError(),
        ]
        with self.assertRaises(PermissionError):
            access.play_friend_guidance("visitor-b", "profile-b", "owner-a", "job-1")
        generate.assert_called_once()

    @patch("voice_profiles.voice_binding_active", return_value=False)
    @patch.object(synthesis, "synthesize_profile_voice", return_value=b"audio")
    def test_revoked_voice_binding_prevents_audio_delivery(self, generate, binding):
        with self.assertRaises(PermissionError):
            access.play_friend_guidance("visitor-b", "profile-b", "owner-a", "job-1")
        generate.assert_called_once()

    @patch("voice_credits.listener_credit_balance")
    def test_nonpilot_page_does_no_credit_lookup(self, balance):
        self.assertIsNone(access.friend_voice_offer("visitor-b", "another", "profile-other"))
        balance.assert_not_called()


if __name__ == "__main__":
    unittest.main()
