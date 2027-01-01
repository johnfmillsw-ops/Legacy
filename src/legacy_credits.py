"""Non-expiring Legacy grants. Callers supply an authenticated user and a transaction.

A grant is available from its UTC month onward. Never copy balances into a new
month. Job timestamps record activity, while a debit identifies its funding grant.
The caller commits the debit and the associated job transition together.
"""

# Old artwork fingerprints are bare hashes and mean the fee was already debited.
# Version 2 holds funds while running, then debits only on successful completion.
# This also permits a multi-credit cover to span grants without a split refund.
ARTWORK_VERSION = "v2:"


def credit_totals(cur, owner_id):
    """One snapshot covers issued grants, charges and unexpired artwork holds."""
    cur.execute("""
        SELECT COALESCE(SUM(allocated_turns), 0) AS allocated_turns,
               COALESCE(SUM(used_turns), 0) + (
                   SELECT COALESCE(SUM(token_cost), 0) FROM journal_artwork_jobs
                   WHERE owner_id = %s AND state = 'running'
                     AND starts_with(fingerprint, %s)
                     AND created_utc >= NOW() - INTERVAL '10 minutes'
               ) AS used_turns
        FROM philosopher_turn_credits
        WHERE user_id = %s AND month_utc <= date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
    """, (owner_id, ARTWORK_VERSION, owner_id))
    row = cur.fetchone()
    return {**row, "remaining_turns": row["allocated_turns"] - row["used_turns"]}


def available_grants(cur, owner_id, amount):
    """Lock in issue order. The next statement sees holds committed while waiting."""
    if type(amount) is not int or amount <= 0:
        raise ValueError("Invalid credit cost.")
    cur.execute("""
        SELECT month_utc, allocated_turns - used_turns AS available
        FROM philosopher_turn_credits
        WHERE user_id = %s AND month_utc <= date_trunc('month', NOW() AT TIME ZONE 'UTC')::date
              AND allocated_turns > used_turns
        ORDER BY month_utc FOR NO KEY UPDATE
    """, (owner_id,))
    grants = cur.fetchall()
    if (sum(r["available"] for r in grants) < amount
            or credit_totals(cur, owner_id)["remaining_turns"] < amount):
        return []
    return grants


def debit_credits(cur, owner_id, amount):
    """Spend oldest grants first. A reply always has one exact refund source."""
    grants = available_grants(cur, owner_id, amount)
    if not grants:
        return None
    for grant in grants:
        take = min(grant["available"], amount)
        cur.execute("""
            UPDATE philosopher_turn_credits
            SET used_turns = used_turns + %s, updated_utc = NOW()
            WHERE user_id = %s AND month_utc = %s AND allocated_turns - used_turns >= %s
            RETURNING month_utc
        """, (take, owner_id, grant["month_utc"], take))
        if cur.fetchone() is None:
            raise RuntimeError("Credit reservation changed during debit.")
        amount -= take
        if not amount:
            return grants[0]["month_utc"]
    raise RuntimeError("Incomplete credit debit.")
