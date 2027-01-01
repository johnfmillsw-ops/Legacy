"""Non-expiring listener voice credits, independent of voice ownership.

One voice credit covers one Unicode character. Legacy reply and artwork credits are separate.
These are internal allowances, not ElevenLabs credits or dollar balances.
UTC months identify grants. The separate owner usage limit remains monthly.
"""


class ListenerCreditsExceeded(Exception):
    """The listener has insufficient allocated voice credits."""


def grant_listener_credits(connection, user_id, monthly_characters):
    """Set this month's grant. Older grants and reservations are unchanged."""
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
        SELECT COALESCE(SUM(allocated_characters - reserved_characters), 0) AS remaining
        FROM voice_listener_credits
        WHERE user_id = %s AND month_utc <= date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
    """, (user_id,)).fetchone()
    return int(row["remaining"])


def reserve_listener_credits(connection, user_id, count):
    """Reserve inside the same transaction as the voice owner's usage cap."""
    if type(count) is not int or not 1 <= count <= 4000:
        raise ValueError("Invalid speech length.")
    rows = connection.execute("""
        SELECT month_utc, allocated_characters - reserved_characters AS available
        FROM voice_listener_credits
        WHERE user_id = %s AND month_utc <= date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
              AND allocated_characters > reserved_characters
        ORDER BY month_utc FOR NO KEY UPDATE
    """, (user_id,)).fetchall()
    total = sum(row["available"] for row in rows)
    if total < count:
        raise ListenerCreditsExceeded("Not enough voice credits.")
    outstanding = count
    for index, row in enumerate(rows):
        amount = min(outstanding, row["available"])
        # A request spanning multiple grants still counts only once.
        changed = connection.execute("""
            UPDATE voice_listener_credits
            SET reserved_characters = reserved_characters + %s,
                generation_requests = generation_requests + %s
            WHERE user_id = %s AND month_utc = %s
              AND allocated_characters - reserved_characters >= %s
            RETURNING user_id
        """, (amount, int(index == 0), user_id, row["month_utc"], amount)).fetchone()
        if not changed:
            raise RuntimeError("Voice reservation changed during debit.")
        outstanding -= amount
        if not outstanding:
            return total - count
    raise RuntimeError("Incomplete voice debit.")
