"""Restricted pilot configuration and authorization for completed friend replies."""

import os


def voice_playback_allowed(owner_id, profile_id):
    """Existing pilot gate, not general consent or visitor authorization."""
    mode = os.getenv("LEGACY_VOICE_MODE", "disabled").strip().lower()
    if not owner_id or not profile_id or mode != "restricted":
        return False
    allowed_owner = os.getenv("LEGACY_VOICE_OWNER_ID", "").strip()
    allowed_profile = os.getenv("LEGACY_VOICE_PROFILE_ID", "").strip()
    return bool(
        allowed_owner and allowed_profile
        and str(owner_id) == allowed_owner and str(profile_id) == allowed_profile
    )


def _pilot_target(friend_id):
    profile_id = os.getenv("LEGACY_VOICE_PROFILE_ID", "").strip()
    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    if not voice_id or not voice_playback_allowed(friend_id, profile_id):
        return None
    return profile_id, voice_id


def friend_voice_offer(viewer_id, friend_id, friend_profile_id):
    """Display hint only. Non-pilot page views do no voice database work."""
    target = _pilot_target(friend_id)
    if not target or viewer_id == friend_id or target[0] != friend_profile_id:
        return None
    from database import database_connection
    from voice_credits import listener_credit_balance
    from voice_profiles import voice_binding_active
    with database_connection() as connection:
        if not voice_binding_active(connection, friend_id, friend_profile_id, target[1]):
            return None
        return {"credits": listener_credit_balance(connection, viewer_id)}


def _authorized_answer(viewer_id, viewer_profile_id, friend_id, job_id):
    # Delegate all friendship, consent, ownership and historical block checks
    # to the existing Guidance retrieval implementation. No model invocation.
    from guidance_jobs import get_friend_guidance_job
    from voice_profiles import normalize_speech_text
    job = get_friend_guidance_job(job_id, viewer_id, viewer_profile_id, friend_id)
    if job is None or job["status"] != "completed":
        raise PermissionError("Completed friend response unavailable.")
    return normalize_speech_text(job.get("answer"))


def play_friend_guidance(viewer_id, viewer_profile_id, friend_id, job_id):
    """Generate speech exclusively for an authorized stored completed response."""
    if (
        not viewer_id or not viewer_profile_id or viewer_id == friend_id
        or not friend_id or len(friend_id) > 64 or not job_id or len(job_id) > 64
    ):
        raise PermissionError("Voice access denied.")
    target = _pilot_target(friend_id)
    if not target:
        raise PermissionError("Voice access denied.")
    profile_id, voice_id = target

    answer = _authorized_answer(viewer_id, viewer_profile_id, friend_id, job_id)
    from voice_synthesis import synthesize_profile_voice
    audio = synthesize_profile_voice(
        answer, friend_id, profile_id,
        expected_voice_id=voice_id, listener_id=viewer_id,
    )

    # In-flight synthesis cannot be undone, but do not release the audio
    # if Guidance access or the pilot enrollment was revoked in the meantime.
    if _pilot_target(friend_id) != target or _authorized_answer(
        viewer_id, viewer_profile_id, friend_id, job_id
    ) != answer:
        raise PermissionError("Voice access changed.")
    from database import database_connection
    from voice_profiles import voice_binding_active
    from voice_credits import listener_credit_balance
    with database_connection() as connection:
        if not voice_binding_active(connection, friend_id, profile_id, voice_id):
            raise PermissionError("Voice access changed.")
        return audio, listener_credit_balance(connection, viewer_id)
