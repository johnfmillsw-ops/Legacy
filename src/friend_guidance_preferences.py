"""Owner-controlled Friend Guidance consent.

Consent is independent of ordinary memory sharing,
tagging, and the owner's own Guidance preferences.
"""


def set_friend_guidance_consent(
    owner_id,
    profile_id,
    enabled,
):
    """Set explicit owner consent without triggering AI processing."""

    if type(enabled) is not bool:
        raise ValueError(
            "Friend Guidance consent must be explicit."
        )

    from database import database_connection

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE profiles
                SET profile_data = jsonb_set(jsonb_set(
                    profile_data,
                    '{consent,allow_friend_guidance}',
                    to_jsonb(%s::boolean),
                    true
                ),
                    '{consent,friend_guidance_version}',
                    '2'::jsonb,
                    true
                )
                WHERE id = %s
                  AND owner_id = %s
                  AND jsonb_typeof(profile_data) = 'object'
                  AND jsonb_typeof(
                      profile_data->'consent'
                  ) = 'object'
                  AND profile_data->'meta'
                      ->>'owner_id' = %s
                  AND profile_data->'meta'
                      ->>'profile_id' = %s
                  AND (
                      NOT %s::boolean
                      OR (
                          profile_data
                              #> '{consent,has_consent}'
                              = 'true'::jsonb
                          AND profile_data
                              #> '{consent,allow_remote_processing}'
                              = 'true'::jsonb
                      )
                  )
                RETURNING id
            """, (
                enabled,
                profile_id,
                owner_id,
                owner_id,
                profile_id,
                enabled,
            ))

            if cursor.fetchone() is None:
                raise PermissionError(
                    "Profile ownership could not be verified."
                )

    return enabled
