"""Shared journal artwork using the existing Legacy credit balance. No journal text or learning."""
import base64
import hashlib
import os
import re
from uuid import uuid4

from database import database_connection
from legacy_credits import ARTWORK_VERSION, available_grants, credit_totals, debit_credits
from artwork_metadata import CATEGORIES, classify, search_terms

STYLES = {"ink wash": "fine-art ink wash", "photography": "fine-art photography", "abstract": "expressive abstract art"}
ID = re.compile(r"[0-9a-f]{32}\Z")
PAGE = 18
LOCK = "legacy-journal-artwork-budget-v1"


class ArtworkError(Exception):
    pass


def _positive(name, default, ceiling):
    try:
        return max(1, min(ceiling, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def cost():
    return _positive("LEGACY_ARTWORK_TOKEN_COST", 1, 1000)


def paid_enabled():
    return bool(os.getenv("XAI_API_KEY"))


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def require_personal(cur, journal_id, profile_id, owner_id):
    # Check ownership and journal type without reading any journal content.
    cur.execute("""SELECT j.id FROM journals j JOIN profiles p ON p.id=j.profile_id
                   WHERE j.id=%s AND p.id=%s AND p.owner_id=%s""",
                (journal_id, profile_id, owner_id))
    if not cur.fetchone():
        raise PermissionError("Journal access denied.")
    cur.execute("SELECT to_regclass('journal_philosophy_guides') AS guides")
    if cur.fetchone()["guides"]:
        cur.execute("SELECT 1 FROM journal_philosophy_guides WHERE journal_id=%s", (journal_id,))
        if cur.fetchone():
            raise PermissionError("Philosopher journals keep their philosopher portrait.")


def validate_selection(cur, artwork_id, journal_id, profile_id, owner_id):
    require_personal(cur, journal_id, profile_id, owner_id)
    if artwork_id:
        if not valid_id(artwork_id):
            raise ValueError("Invalid artwork selection.")
        cur.execute("SELECT 1 FROM journal_artwork_images WHERE id=%s AND visible", (artwork_id,))
        if not cur.fetchone():
            raise ValueError("This cover is no longer available.")


def _balance(cur, owner_id):
    return credit_totals(cur, owner_id)["remaining_turns"]


def _release_failed(cur, owner_id, job):
    # Failed v2 holds disappear from the balance on the state change itself.
    if job["fingerprint"].startswith(ARTWORK_VERSION):
        return
    month, amount = job["credit_month"], job["token_cost"]
    # Refund only the account/month that originally paid, never the current month by assumption.
    cur.execute("""UPDATE philosopher_turn_credits SET used_turns=used_turns-%s,updated_utc=NOW()
                   WHERE user_id=%s AND month_utc=%s AND used_turns >= %s RETURNING used_turns""",
                (amount, owner_id, month, amount))
    if not cur.fetchone():
        raise RuntimeError("Cannot reconcile the original credit reservation.")


def library(owner_id, offset, query="", category="all"):
    if category != "all" and category not in CATEGORIES:
        raise ValueError("Invalid artwork category.")
    predicate = ["visible"]
    parameters = []
    if category != "all":
        predicate.append("category = %s")
        parameters.append(category)
    terms = search_terms(query)
    if terms:
        predicate.append("to_tsvector('english', title || ' ' || category || ' ' || tags) @@ to_tsquery('english', %s)")
        parameters.append(terms)
    # All predicates are fixed application SQL; every user value is a bound parameter.
    where = " AND ".join(predicate)
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT id, title, category FROM journal_artwork_images WHERE {where}
                       ORDER BY created_utc DESC, id LIMIT %s OFFSET %s""", (*parameters, PAGE + 1, offset))
        rows = cur.fetchall()
        return {"images": rows[:PAGE], "next_offset": offset + PAGE if len(rows) > PAGE else None,
                "categories": [{"id": key, "label": label} for key, label in CATEGORIES.items()],
                "balance": _balance(cur, owner_id), "cost": cost(), "paid_enabled": paid_enabled()}


def image_bytes(artwork_id):
    if not valid_id(artwork_id):
        return None
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT image_data FROM journal_artwork_images WHERE id=%s AND visible", (artwork_id,))
        row = cur.fetchone()
        return bytes(row["image_data"]) if row else None


def _provider(prompt, style):
    # Reuse the already configured client, not chat, embedding, or personality APIs.
    from llm import _get_client
    from philosopher_catalog_preparation import normalize_portrait
    result = _get_client().with_options(max_retries=0, timeout=65.0).images.generate(
        model="grok-imagine-image", n=1, response_format="b64_json",
        prompt=("Create original square journal-cover artwork, " + STYLES[style] +
                ". Art only, no lettering, watermarks, logos, personal information, identifiable private people, "
                "explicit sexual imagery, or graphic violence. This artwork is intended for a shared general audience. "
                "Requested visual subject: " + prompt))
    encoded = result.data[0].b64_json
    if not isinstance(encoded, str) or len(encoded) > 14_000_000:
        raise ValueError("Invalid image response.")
    return normalize_portrait(base64.b64decode(encoded, validate=True))


def _job_result(cur, job, owner):
    return {"status": job["state"], "artwork_id": job["artwork_id"], "balance": _balance(cur, owner)}


def generate(owner_id, profile_id, journal_id, request_id, prompt, style, consent, expected_cost, provider=None):
    if not paid_enabled():
        raise ArtworkError("AI image provider is not configured.")
    if not valid_id(request_id) or not valid_id(journal_id) or style not in STYLES:
        raise ValueError("Invalid image request.")
    prompt = prompt.strip()
    if not 3 <= len(prompt) <= 500 or consent != "yes":
        raise ValueError("Enter an image description and agree to share the artwork.")
    # Prompt is never persisted; hash prevents reusing a request ID for another prompt.
    fingerprint = hashlib.sha256((request_id + "\0" + style + "\0" + prompt).encode()).hexdigest()
    # Compute safe search metadata in memory, without an extra AI request.
    title, category, tags = classify(prompt, style)
    token_cost = cost()
    with database_connection() as conn, conn.cursor() as cur:
        require_personal(cur, journal_id, profile_id, owner_id)
        # One global transaction lock covers the quota, reservations and terminal transitions.
        # No database connection or lock remains open during the expensive provider call.
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        cur.execute("""UPDATE journal_artwork_jobs SET state='failed', finished_utc=NOW()
                       WHERE owner_id=%s AND state='running' AND created_utc < NOW()-INTERVAL '10 minutes'
                       RETURNING fingerprint, credit_month, token_cost""", (owner_id,))
        for expired in cur.fetchall():
            _release_failed(cur, owner_id, expired)
        cur.execute("SELECT * FROM journal_artwork_jobs WHERE owner_id=%s AND request_id=%s", (owner_id, request_id))
        prior = cur.fetchone()
        if prior:
            if prior["fingerprint"] not in (fingerprint, ARTWORK_VERSION + fingerprint):
                raise ValueError("This request ID has already been used.")
            return _job_result(cur, prior, owner_id)
        if expected_cost != token_cost:
            raise ArtworkError("The credit cost has changed. Refresh the image library before generating.")
        cur.execute("SELECT 1 FROM journal_artwork_jobs WHERE owner_id=%s AND state='running'", (owner_id,))
        if cur.fetchone():
            raise ArtworkError("An image is already being generated. Try again shortly.")
        cur.execute("""SELECT count(*) AS n FROM journal_artwork_jobs
                       WHERE created_utc >= date_trunc('day', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")
        if cur.fetchone()["n"] >= _positive("LEGACY_ARTWORK_DAILY_LIMIT", 20, 1000):
            raise ArtworkError("Today's AI cover generation limit has been reached.")
        # Hold the full cost in the running job. This transaction releases
        # the grant locks before the image provider is contacted.
        if not available_grants(cur, owner_id, token_cost):
            raise ArtworkError("Not enough Legacy credits.")
        cur.execute("""INSERT INTO journal_artwork_jobs
                       (owner_id, request_id, fingerprint, token_cost, credit_month, state)
                       VALUES (%s,%s,%s,%s,date_trunc('month',NOW() AT TIME ZONE 'UTC')::date,'running')""",
                    (owner_id, request_id, ARTWORK_VERSION + fingerprint, token_cost))
    try:
        data = (provider or _provider)(prompt, style)
        if not isinstance(data, bytes) or len(data) > 2_000_000 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise ValueError("Invalid normalized artwork.")
    except Exception:
        # Do not expose provider diagnostics, prompts, or credentials. Failed calls
        # refund the reserved credits, but still count toward the provider attempt cap.
        with database_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
            cur.execute("""UPDATE journal_artwork_jobs SET state='failed', finished_utc=NOW()
                           WHERE owner_id=%s AND request_id=%s AND state='running' RETURNING fingerprint, credit_month, token_cost""",
                        (owner_id, request_id))
            failed = cur.fetchone()
            if failed:
                _release_failed(cur, owner_id, failed)
            return {"status": "failed", "artwork_id": None, "balance": _balance(cur, owner_id)}
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        cur.execute("""SELECT state, artwork_id, token_cost,
                              created_utc < NOW() - INTERVAL '10 minutes' AS expired
                       FROM journal_artwork_jobs WHERE owner_id=%s AND request_id=%s FOR UPDATE""",
                    (owner_id, request_id))
        job = cur.fetchone()
        if job["state"] != "running":
            return _job_result(cur, job, owner_id)
        if job["expired"]:
            cur.execute("""UPDATE journal_artwork_jobs SET state='failed', finished_utc=NOW()
                           WHERE owner_id=%s AND request_id=%s""", (owner_id, request_id))
            return {"status": "failed", "artwork_id": None, "balance": _balance(cur, owner_id)}
        digest = hashlib.sha256(data).hexdigest()
        artwork_id = uuid4().hex
        cur.execute("""INSERT INTO journal_artwork_images (id,title,sha256,image_data,category,tags)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (sha256) DO NOTHING RETURNING id""",
                    (artwork_id, title, digest, data, category, tags))
        inserted = cur.fetchone()
        if not inserted:
            cur.execute("SELECT id, visible FROM journal_artwork_images WHERE sha256=%s", (digest,))
            existing = cur.fetchone()
            if not existing or not existing["visible"]:
                cur.execute("""UPDATE journal_artwork_jobs SET state='failed', finished_utc=NOW()
                               WHERE owner_id=%s AND request_id=%s""", (owner_id, request_id))
                return {"status": "failed", "artwork_id": None, "balance": _balance(cur, owner_id)}
            artwork_id = existing["id"]
        cur.execute("""UPDATE journal_artwork_jobs SET state='completed', artwork_id=%s, finished_utc=NOW()
                       WHERE owner_id=%s AND request_id=%s""", (artwork_id, owner_id, request_id))
        # The completed row no longer counts as a hold. The charge and image
        # become visible together, or the transaction rolls back in full.
        if debit_credits(cur, owner_id, job["token_cost"]) is None:
            raise RuntimeError("Cannot settle artwork credit hold.")
        return {"status": "completed", "artwork_id": artwork_id, "balance": _balance(cur, owner_id)}
