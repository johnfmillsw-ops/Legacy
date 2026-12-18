"""Account-scoped voice metadata and conservative character allowances.

Internal server operations, not HTTP authorization. Future visitor playback
must independently authorize the actual visitor and completed Guidance job.
No personality, memory, cognitive or Guidance calculations occur here.
"""

import re


MAX_MONTHLY_CHARACTERS = 1_000_000
MAX_RESPONSE_CHARACTERS = 4_000


class VoiceAllowanceExceeded(Exception):
    """The requested generation would exceed the allocated monthly allowance."""


def normalize_speech_text(text):
    if not isinstance(text, str):
        raise ValueError("Invalid speech text.")
    text = text.strip()
    if not text or len(text) > MAX_RESPONSE_CHARACTERS:
        raise ValueError("Invalid speech text length.")
    return text


def _validate_voice_id(voice_id):
    if not isinstance(voice_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", voice_id
    ):
        raise ValueError("Invalid provider voice ID.")
    return voice_id


def enroll_existing_voice(
    connection, owner_id, profile_id, provider_voice_id, monthly_character_limit
):
    """Record explicit owner consent for a voice already provisioned externally.

    Caller must have obtained the owner's consent and verified the provider
    binding. Re-enrollment never erases the current month's usage.
    """
    voice_id = _validate_voice_id(provider_voice_id)
    if type(monthly_character_limit) is not int or not (
        0 <= monthly_character_limit <= MAX_MONTHLY_CHARACTERS
    ):
        raise ValueError("Invalid monthly voice allowance.")
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT id FROM profiles
            WHERE id = %s AND owner_id = %s
            FOR UPDATE
        """, (profile_id, owner_id))
        if cursor.fetchone() is None:
            raise PermissionError("Voice profile access denied.")
        cursor.execute("""
            INSERT INTO voice_profiles AS vp (
                profile_id, provider_voice_id, enabled, monthly_character_limit
            )
            VALUES (%s, %s, TRUE, %s)
            ON CONFLICT (profile_id) DO UPDATE SET
                provider_voice_id = EXCLUDED.provider_voice_id,
                enabled = TRUE,
                monthly_character_limit = EXCLUDED.monthly_character_limit,
                consent_utc = NOW(),
                updated_utc = NOW()
            WHERE vp.provider_voice_id IS DISTINCT FROM EXCLUDED.provider_voice_id
               OR NOT vp.enabled
               OR vp.monthly_character_limit IS DISTINCT FROM EXCLUDED.monthly_character_limit
        """, (profile_id, voice_id, monthly_character_limit))


def disable_profile_voice(connection, owner_id, profile_id):
    """Disable future reservations without deleting the clone or its usage."""
    result = connection.execute("""
        UPDATE voice_profiles vp
        SET enabled = FALSE, updated_utc = NOW()
        FROM profiles p
        WHERE vp.profile_id = p.id AND p.id = %s AND p.owner_id = %s
    """, (profile_id, owner_id))
    if result.rowcount != 1:
        raise PermissionError("Voice profile access denied.")


def voice_profile_status(connection, owner_id, profile_id):
    """Owner-scoped metadata, excluding the provider's private voice ID."""
    return connection.execute("""
        SELECT vp.enabled, vp.monthly_character_limit,
               COALESCE(vu.reserved_characters, 0) AS reserved_characters,
               COALESCE(vu.generation_requests, 0) AS generation_requests,
               date_trunc('month', NOW() AT TIME ZONE 'UTC')::date AS month_utc
        FROM voice_profiles vp
        JOIN profiles p ON p.id = vp.profile_id
        LEFT JOIN voice_monthly_usage vu
          ON vu.profile_id = vp.profile_id
         AND vu.month_utc = date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
        WHERE p.id = %s AND p.owner_id = %s
    """, (profile_id, owner_id)).fetchone()


def reserve_voice_usage(
    connection, owner_id, profile_id, text, *, expected_voice_id=None
):
    """Atomically reserve allowance before external synthesis.

    Caller must commit the reservation before calling the provider. A
    provider timeout may still be billable, so attempted generations are
    deliberately retained. This tracks characters, not vendor credits.
    """
    text = normalize_speech_text(text)
    count = len(text)
    with connection.cursor() as cursor:
        # Serialize requests for this voice, including changes to its allowance.
        cursor.execute("""
            SELECT vp.provider_voice_id, vp.enabled, vp.monthly_character_limit
            FROM voice_profiles vp
            JOIN profiles p ON p.id = vp.profile_id
            WHERE p.id = %s AND p.owner_id = %s
            FOR UPDATE OF vp
        """, (profile_id, owner_id))
        row = cursor.fetchone()
        if not row or not row["enabled"]:
            raise PermissionError("Voice playback is disabled.")
        voice_id = _validate_voice_id(row["provider_voice_id"])
        if expected_voice_id is not None and voice_id != expected_voice_id:
            raise PermissionError("Configured pilot voice does not match enrollment.")
        limit = row["monthly_character_limit"]
        if count > limit:
            raise VoiceAllowanceExceeded("Monthly voice allowance exhausted.")
        cursor.execute("""
            INSERT INTO voice_monthly_usage AS vu
                (profile_id, month_utc, reserved_characters, generation_requests)
            VALUES (
                %s, date_trunc('month', NOW() AT TIME ZONE 'UTC')::date, %s, 1
            )
            ON CONFLICT (profile_id, month_utc) DO UPDATE SET
                reserved_characters = vu.reserved_characters + EXCLUDED.reserved_characters,
                generation_requests = vu.generation_requests + 1
            WHERE vu.reserved_characters + EXCLUDED.reserved_characters <= %s
            RETURNING reserved_characters
        """, (profile_id, count, limit))
        if cursor.fetchone() is None:
            raise VoiceAllowanceExceeded("Monthly voice allowance exhausted.")
        return voice_id, text


def voice_binding_active(connection, owner_id, profile_id, provider_voice_id):
    """Check an exact active provider binding without exposing its ID."""
    return connection.execute("""
        SELECT 1 FROM voice_profiles vp
        JOIN profiles p ON p.id = vp.profile_id
        WHERE p.id = %s AND p.owner_id = %s
          AND vp.provider_voice_id = %s AND vp.enabled IS TRUE
    """, (profile_id, owner_id, provider_voice_id)).fetchone() is not None
