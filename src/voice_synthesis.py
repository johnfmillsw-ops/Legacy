"""Single ElevenLabs transport for enrolled profile voices.

Owner narration is device-local and never enters this module.
"""

import os
import json
from urllib.request import Request, urlopen
from urllib.parse import quote

from voice_profiles import normalize_speech_text, reserve_voice_usage
from voice_credits import reserve_listener_credits


def _provider_config():
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    model_id = os.getenv("ELEVENLABS_MODEL_ID", "").strip()
    if not api_key or not model_id:
        raise RuntimeError("Voice synthesis is not configured.")
    return api_key, model_id


def synthesize_profile_voice(
    text, owner_id, profile_id, *, connection_factory=None,
    expected_voice_id=None, listener_id=None,
):
    """Internal transport; the caller must independently authorize access.

    Visitor calls supply listener_id. Only the explicitly local administrative
    preview omits it. Both visitor credits and the owner voice's protective
    cap reserve in one transaction, before any provider request.
    """
    text = normalize_speech_text(text)
    if listener_id is not None and (not listener_id or listener_id == owner_id):
        raise PermissionError("Invalid voice listener.")
    api_key, model_id = _provider_config()
    if connection_factory is None:
        from database import database_connection
        connection_factory = database_connection
    with connection_factory() as connection:
        # Explicit rollback on denial, including a failure of the listener
        # debit after the owner cap was reserved. Never hold locks over I/O.
        try:
            voice_id, text = reserve_voice_usage(
                connection, owner_id, profile_id, text,
                expected_voice_id=expected_voice_id,
            )
            if listener_id is not None:
                reserve_listener_credits(connection, listener_id, len(text))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
    return _request_audio(text, voice_id, api_key, model_id)


def _request_audio(text, voice_id, api_key, model_id):
    payload = json.dumps({
        "text": text,
        "model_id": model_id,
    }).encode("utf-8")
    endpoint = (
        "https://api.elevenlabs.io/v1/text-to-speech/"
        + quote(voice_id, safe="")
    )
    request = Request(
        endpoint,
        data=payload,
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )
    with urlopen(request, timeout=60) as response:
        if response.headers.get_content_type() != "audio/mpeg":
            raise RuntimeError("Unexpected audio response.")
        audio = response.read(10 * 1024 * 1024 + 1)
        if not audio or len(audio) > 10 * 1024 * 1024:
            raise RuntimeError("Invalid audio response.")
        return audio
