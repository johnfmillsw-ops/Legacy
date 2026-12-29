"""Import the agreed roster once on the designated Render service.

All approved figures are listed immediately. Asset generation is a separate,
explicit administrator action. Startup never calls an AI provider.
"""
import logging
import os
import re
from pathlib import Path

from database import database_connection
from philosopher_catalog import normalize_alias
from philosopher_curated_roster import ROSTER

LOGGER = logging.getLogger(__name__)
RENDER_SERVICE_ID = "srv-d7gltujbc2fs73fpfdd0"
BATCH_ID = "legacy-agreed-philosophers-v1"


def _policy_available(conn):
    row = conn.execute(
        """SELECT
             EXISTS (SELECT 1 FROM pg_constraint
                     WHERE conrelid=to_regclass('public.philosopher_catalog')
                       AND conname='philosopher_catalog_check') AS has_check,
             EXISTS (SELECT 1 FROM pg_constraint
                     WHERE conrelid=to_regclass('public.philosopher_catalog')
                       AND conname='philosopher_catalog_check'
                       AND pg_get_constraintdef(oid) ILIKE '%death_year%') AS age_gate"""
    ).fetchone()
    return row["has_check"] and not row["age_gate"]


def validated_roster():
    result, seen_ids, seen_names = [], set(), set()
    for name, qid, aliases, guidance in ROSTER:
        if not re.fullmatch(r"Q[1-9][0-9]*", qid) or not 1 <= len(name) <= 160:
            raise ValueError("Invalid curated catalog entry.")
        identifier = "wd-" + qid.lower()
        keys = {normalize_alias(value) for value in (name, *aliases)}
        if identifier in seen_ids or keys.intersection(seen_names):
            raise ValueError("Duplicate curated catalog ID or alias: " + name)
        if not guidance.strip():
            raise ValueError("Missing reflection guidance: " + name)
        seen_ids.add(identifier)
        seen_names.update(keys)
        framework = (
            "Reflective dialogue inspired by " + name + ". " + guidance +
            " Use the writer's own experiences as the starting point. Do not invent "
            "historical quotations or personal experiences, diagnose the writer, "
            "or assert what the writer believes. Respect uncertainty and agency."
        )
        result.append((identifier, name, qid, sorted(keys), framework))
    if len(result) != 50:
        raise ValueError("Unexpected curated roster size.")
    return result


def _apply(conn):
    entries = validated_roster()
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                     ("legacy-philosopher-catalog-registration",))
        if not _policy_available(conn):
            migration = Path(__file__).with_name("philosopher_catalog_policy_migration.sql")
            conn.execute(migration.read_text(encoding="utf-8"), prepare=False)
        if not _policy_available(conn):
            raise RuntimeError("Catalog policy migration did not complete.")

        exists = conn.execute(
            "SELECT to_regclass('public.legacy_philosopher_catalog_imports') AS table_name"
        ).fetchone()["table_name"]
        if not exists:
            conn.execute(
                """CREATE TABLE public.legacy_philosopher_catalog_imports (
                       batch_id TEXT PRIMARY KEY,
                       applied_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
                   )"""
            )
        done = conn.execute(
            "SELECT 1 FROM public.legacy_philosopher_catalog_imports WHERE batch_id=%s",
            (BATCH_ID,),
        ).fetchone()
        if done:
            return 0, 0

        rows = conn.execute(
            """SELECT p.id, p.display_name, p.review_state, a.alias_key
               FROM philosopher_catalog p LEFT JOIN philosopher_aliases a
                 ON a.philosopher_id=p.id"""
        ).fetchall()
        existing_ids, owners, states = set(), {}, {}
        for row in rows:
            existing_ids.add(row["id"])
            states[row["id"]] = row["review_state"]
            for value in (row["display_name"], row["alias_key"]):
                if value:
                    owners.setdefault(normalize_alias(value), set()).add(row["id"])

        added = preserved = 0
        for identifier, name, qid, keys, framework in entries:
            matches = {owner for key in keys for owner in owners.get(key, ())}
            if identifier in existing_ids:
                matches.add(identifier)
            if len(matches) > 1 or any(states.get(owner) != "approved" for owner in matches):
                raise ValueError("Existing catalog identity requires review: " + name)
            if matches:
                preserved += 1
                continue
            conn.execute(
                """INSERT INTO philosopher_catalog
                     (id,display_name,death_year,historical_reference,review_state,
                      reviewed_utc,reviewed_by,framework)
                   VALUES (%s,%s,NULL,%s,'approved',NOW(),%s,%s)""",
                (identifier, name, "https://www.wikidata.org/wiki/" + qid,
                 "Legacy owner-approved roster", framework),
            )
            for key in keys:
                conn.execute(
                    "INSERT INTO philosopher_aliases(alias_key,philosopher_id) VALUES (%s,%s)",
                    (key, identifier),
                )
                owners.setdefault(key, set()).add(identifier)
            existing_ids.add(identifier)
            states[identifier] = "approved"
            added += 1
        conn.execute(
            "INSERT INTO public.legacy_philosopher_catalog_imports(batch_id) VALUES (%s)",
            (BATCH_ID,),
        )
    return added, preserved


def initialize_curated_catalog(*, allow_write=False):
    """Import on the designated service, keeping unrelated pages available on error."""
    on_designated_service = os.environ.get("RENDER_SERVICE_ID") == RENDER_SERVICE_ID
    if not allow_write and not on_designated_service:
        return False
    try:
        if not os.environ.get("DATABASE_URL"):
            raise RuntimeError("DATABASE_URL is required for catalog import.")
        with database_connection() as conn:
            added, preserved = _apply(conn)
        LOGGER.info("Legacy philosopher roster checked. Added %d, preserved %d.", added, preserved)
        return True
    except Exception:
        LOGGER.exception("Legacy philosopher catalog initialization failed. No partial import was committed.")
        return False
