"""Listener-owned monthly voice credits, independent of voice ownership.

One Legacy pilot credit reserves one Unicode character of speech text.
These are internal allowances, not ElevenLabs credits or dollar balances.
Manual grants are per UTC calendar month. Nothing resets or polls in the background.
"""


class ListenerCreditsExceeded(Exception):
    """The listener has insufficient allocated voice credits."""


def grant_listener_credits(connection, user_id, monthly_characters):
    """Set this month's allocation without resetting already reserved credits."""
    if type(monthly_characters) is not int or not 0 <= monthly_characters <= 1_000_000:
        raise ValueError("Invalid listener allocation.")
    row = connection.execute("""
        INSERT INTO voice_listener_credits AS vc
            (user_id, month_utc, allocated_characters)
        SELECT id, date_trunc('month', NOW() AT TIME ZONE 'UTC')::date, %s
        FROM users WHERE id = %s
        ON CONFLICT (user_id, month_utc) DO UPDATE
        SET allocated_characters = EXCLUDED.allocated_characters
        WHERE EXCLUDED.allocated_characters >= vc.reserved_characters
        RETURNING user_id
    """, (monthly_characters, user_id)).fetchone()
    if not row:
        raise ValueError("Unknown account or allocation below already reserved usage.")


def listener_credit_balance(connection, user_id):
    row = connection.execute("""
        SELECT allocated_characters - reserved_characters AS remaining
        FROM voice_listener_credits
        WHERE user_id = %s
          AND month_utc = date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
    """, (user_id,)).fetchone()
    return int(row["remaining"]) if row else 0


def reserve_listener_credits(connection, user_id, count):
    """Reserve inside the same transaction as the voice owner's usage cap."""
    if type(count) is not int or not 1 <= count <= 4000:
        raise ValueError("Invalid speech length.")
    row = connection.execute("""
        UPDATE voice_listener_credits
        SET reserved_characters = reserved_characters + %s,
            generation_requests = generation_requests + 1
        WHERE user_id = %s
          AND month_utc = date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
          AND allocated_characters - reserved_characters >= %s
        RETURNING allocated_characters - reserved_characters AS remaining
    """, (count, user_id, count)).fetchone()
    if row is None:
        raise ListenerCreditsExceeded("Not enough voice credits.")
    return int(row["remaining"])
