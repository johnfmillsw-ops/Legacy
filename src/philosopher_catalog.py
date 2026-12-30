"""Shared philosopher content. No provider, payment or learning dependencies.

The write operations are for a trusted server-side catalog administrator or
worker, never public/client input. A future worker must commit its lease before
calling any provider. Failed/expired claims are NOT automatically retried.
"""
import re
import unicodedata
from uuid import uuid4

from psycopg.rows import dict_row


class CatalogUnavailable(ValueError):
    pass


def normalize_alias(value):
    if not isinstance(value, str):
        raise ValueError("Invalid philosopher name.")
    normalized = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if not 1 <= len(normalized) <= 200:
        raise ValueError("Invalid philosopher name.")
    return normalized


def language_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", value):
        raise ValueError("Invalid language code.")
    return value


def asset_key(kind, language):
    language = language_code(language)
    if (kind == "portrait" and language == "und") or (kind == "questions" and language != "und"):
        return kind, language
    raise ValueError("Invalid asset type or language.")


def _approved(cur, philosopher_id, lock=False):
    cur.execute(
        """SELECT id, display_name, framework
           FROM philosopher_catalog WHERE id=%s AND review_state='approved'"""
        + (" FOR SHARE" if lock else ""),
        (philosopher_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise CatalogUnavailable("Philosopher is not available.")
    return row


def find_philosopher(conn, name):
    """Look up a canonical ID, reviewed display name, or an explicit alias."""
    key = normalize_alias(name)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT DISTINCT p.id, p.display_name, p.framework
               FROM philosopher_catalog p
               LEFT JOIN philosopher_aliases a ON a.philosopher_id=p.id
               WHERE p.review_state='approved'
                 AND (p.id=%s OR lower(p.display_name)=%s OR a.alias_key=%s)
               ORDER BY p.id LIMIT 2""",
            (key, key, key),
        )
        rows = cur.fetchall()
    if len(rows) > 1:
        raise CatalogUnavailable("Name is ambiguous. Choose the exact catalog figure.")
    return rows[0] if rows else None


def selectable_figures(cur, language="en", *, figure_id=None):
    """Only the owner's complete releases may be offered for a NEW journal.

    Recheck the same conditions under a lock on creation. Existing books have
    a separate read path, so withdrawn figures do not hide saved transcripts.
    """
    asset_key("questions", language)
    sql = """
        SELECT p.id, p.display_name
        FROM philosopher_catalog p
        JOIN philosopher_assets bank
          ON bank.philosopher_id=p.id AND bank.kind='questions' AND bank.language=%s
         AND bank.state='ready' AND bank.review_state='approved'
        JOIN philosopher_assets portrait
          ON portrait.philosopher_id=p.id AND portrait.kind='portrait' AND portrait.language='und'
         AND portrait.state='ready' AND portrait.review_state='approved'
        WHERE p.review_state='approved' AND btrim(p.framework)<>''
          AND portrait.mime_type IN ('image/png','image/jpeg','image/webp')
          AND portrait.byte_size BETWEEN 1 AND 10000000
          AND octet_length(portrait.portrait_data)=portrait.byte_size
          AND encode(sha256(portrait.portrait_data),'hex')=portrait.sha256
          AND EXISTS (
                SELECT 1 FROM philosopher_questions q
                WHERE q.philosopher_id=p.id AND q.language=bank.language
                GROUP BY q.philosopher_id, q.language
                HAVING min(q.ordinal)=1 AND max(q.ordinal)=count(*)
          )
    """
    if figure_id is not None:
        cur.execute(sql + " AND p.id=%s FOR SHARE OF p,bank,portrait", (language, figure_id))
        row = cur.fetchone()
        if row is None:
            raise CatalogUnavailable("This selection is unavailable. Choose another from the list.")
        return [row]

    cur.execute(sql + " ORDER BY p.display_name,p.id", (language,))
    figures = {r["id"]: dict(r, aliases=[], guided_ready=True, portrait_ready=True,
                             conversational_ready=True) for r in cur.fetchall()}
    if figures:
        cur.execute("SELECT philosopher_id,alias_key FROM philosopher_aliases ORDER BY alias_key")
        for row in cur.fetchall():
            figure = figures.get(row["philosopher_id"])
            if figure is not None:
                figure["aliases"].append(row["alias_key"])
    return list(figures.values())


def approved_portrait(conn, philosopher_id):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT a.object_key, a.mime_type, a.sha256, a.byte_size
               FROM philosopher_assets a JOIN philosopher_catalog p ON p.id=a.philosopher_id
               WHERE p.id=%s AND p.review_state='approved'
                 AND a.kind='portrait' AND a.language='und'
                 AND a.state='ready' AND a.review_state='approved'""",
            (philosopher_id,),
        )
        return cur.fetchone()


def approved_questions(conn, philosopher_id, language):
    asset_key("questions", language)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT q.id, q.ordinal, q.question
               FROM philosopher_questions q JOIN philosopher_assets a
                 ON (a.philosopher_id,a.kind,a.language)=(q.philosopher_id,q.asset_kind,q.language)
               JOIN philosopher_catalog p ON p.id=q.philosopher_id
               WHERE q.philosopher_id=%s AND q.language=%s AND p.review_state='approved'
                 AND a.state='ready' AND a.review_state='approved'
               ORDER BY q.ordinal""",
            (philosopher_id, language),
        )
        return cur.fetchall()


def claim_asset(conn, philosopher_id, kind, language):
    """Return a single generation entitlement for a missing asset.

    A future caller must commit the returned lease before any paid request.
    A second caller sees in_progress/available/awaiting_review/needs_review.
    An expired lease is held for manual reconciliation rather than automatically
    charged twice. Nothing here calls a provider or spends credits.
    """
    kind, language = asset_key(kind, language)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        _approved(cur, philosopher_id, lock=True)
        cur.execute(
            """INSERT INTO philosopher_assets (philosopher_id,kind,language)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
            (philosopher_id,kind,language),
        )
        cur.execute(
            """SELECT state, review_state,
                      COALESCE(lease_expires_utc <= NOW(),FALSE) AS expired
               FROM philosopher_assets
               WHERE philosopher_id=%s AND kind=%s AND language=%s FOR UPDATE""",
            (philosopher_id,kind,language),
        )
        row = cur.fetchone()
        if row["state"] == "ready":
            status = {"approved":"available","pending":"awaiting_review","rejected":"needs_review"}[row["review_state"]]
            return {"status":status}
        if row["state"] == "generating":
            return {"status":"needs_reconciliation" if row["expired"] else "in_progress"}
        if row["state"] == "failed":
            return {"status":"needs_reconciliation"}
        token = uuid4().hex
        cur.execute(
            """UPDATE philosopher_assets SET state='generating',
                      lease_token=%s, lease_expires_utc=NOW()+INTERVAL '10 minutes', updated_utc=NOW()
               WHERE philosopher_id=%s AND kind=%s AND language=%s""",
            (token,philosopher_id,kind,language),
        )
        return {"status":"claimed","lease_token":token}


def _require_lease(cur, philosopher_id, kind, language, token):
    _approved(cur, philosopher_id, lock=True)
    cur.execute(
        """SELECT 1 FROM philosopher_assets
           WHERE philosopher_id=%s AND kind=%s AND language=%s
             AND state='generating' AND lease_token=%s FOR UPDATE""",
        (philosopher_id,kind,language,token),
    )
    if cur.fetchone() is None:
        raise CatalogUnavailable("Generation lease is not valid.")


def validate_question_bank(questions):
    if not isinstance(questions,(list,tuple)) or not 1 <= len(questions) <= 100:
        raise ValueError("A question bank must contain 1 to 100 questions.")
    clean = []
    seen = set()
    for item in questions:
        if not isinstance(item,str):
            raise ValueError("Question must be text.")
        item = item.strip()
        key = " ".join(unicodedata.normalize("NFKC",item).casefold().split())
        if not 3 <= len(item) <= 2000 or key in seen:
            raise ValueError("Invalid or duplicate question.")
        seen.add(key)
        clean.append(item)
    return clean


def finish_questions(conn, philosopher_id, language, lease_token, questions):
    """Store one complete bank as ready, but not yet approved."""
    asset_key("questions",language)
    clean = validate_question_bank(questions)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        _require_lease(cur,philosopher_id,"questions",language,lease_token)
        cur.execute(
            "SELECT 1 FROM philosopher_questions WHERE philosopher_id=%s AND language=%s LIMIT 1",
            (philosopher_id,language),
        )
        if cur.fetchone() is not None:
            raise CatalogUnavailable("Question bank already contains content.")
        cur.executemany(
            """INSERT INTO philosopher_questions (id,philosopher_id,language,ordinal,question)
               VALUES (%s,%s,%s,%s,%s)""",
            [(uuid4().hex,philosopher_id,language,i,q) for i,q in enumerate(clean,1)],
        )
        cur.execute(
            """UPDATE philosopher_assets SET state='ready',review_state='pending',
                      lease_token=NULL,lease_expires_utc=NULL,updated_utc=NOW()
               WHERE philosopher_id=%s AND kind='questions' AND language=%s""",
            (philosopher_id,language),
        )


def finish_portrait(conn, philosopher_id, lease_token, object_key, mime_type, sha256, byte_size):
    """Record metadata for an already-uploaded original illustration."""
    if not isinstance(object_key,str) or not object_key.startswith("philosophers/"+philosopher_id+"/"):
        raise ValueError("Portrait object key does not belong to this philosopher.")
    if (not re.fullmatch(r"philosophers/[a-z0-9-]+/[a-zA-Z0-9_./-]+",object_key)
        or ".." in object_key or mime_type not in ("image/webp","image/png","image/jpeg")
        or not isinstance(sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",sha256)
        or type(byte_size) is not int or not 0 < byte_size <= 10_000_000):
        raise ValueError("Invalid portrait metadata.")
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        _require_lease(cur,philosopher_id,"portrait","und",lease_token)
        cur.execute(
            """UPDATE philosopher_assets SET state='ready',review_state='pending',
                      lease_token=NULL,lease_expires_utc=NULL,updated_utc=NOW(),
                      object_key=%s,mime_type=%s,sha256=%s,byte_size=%s
               WHERE philosopher_id=%s AND kind='portrait' AND language='und'""",
            (object_key,mime_type,sha256,byte_size,philosopher_id),
        )


def fail_asset(conn, philosopher_id, kind, language, lease_token):
    kind, language = asset_key(kind,language)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        _require_lease(cur,philosopher_id,kind,language,lease_token)
        cur.execute(
            """UPDATE philosopher_assets SET state='failed',lease_token=NULL,
                      lease_expires_utc=NULL,updated_utc=NOW()
               WHERE philosopher_id=%s AND kind=%s AND language=%s""",
            (philosopher_id,kind,language),
        )


def review_asset(conn, philosopher_id, kind, language, approved, reviewer):
    """Explicit admin review operation. Review identity must be server supplied."""
    kind, language = asset_key(kind,language)
    if type(approved) is not bool or not isinstance(reviewer,str) or not 1 <= len(reviewer.strip()) <= 200:
        raise ValueError("Invalid review.")
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        _approved(cur,philosopher_id,lock=True)
        cur.execute(
            """SELECT state FROM philosopher_assets
               WHERE philosopher_id=%s AND kind=%s AND language=%s FOR UPDATE""",
            (philosopher_id,kind,language),
        )
        row = cur.fetchone()
        if row is None or row["state"] != "ready":
            raise CatalogUnavailable("Asset is not ready for review.")
        if approved and kind == "questions":
            cur.execute(
                """SELECT COUNT(*) AS n, MIN(ordinal) AS first, MAX(ordinal) AS last
                   FROM philosopher_questions WHERE philosopher_id=%s AND language=%s""",
                (philosopher_id,language),
            )
            bank = cur.fetchone()
            if not 1 <= bank["n"] <= 100 or bank["first"] != 1 or bank["last"] != bank["n"]:
                raise CatalogUnavailable("Question bank is incomplete.")
        cur.execute(
            """UPDATE philosopher_assets SET review_state=%s,reviewed_by=%s,
                      reviewed_utc=NOW(),updated_utc=NOW()
               WHERE philosopher_id=%s AND kind=%s AND language=%s""",
            ("approved" if approved else "rejected",reviewer.strip(),philosopher_id,kind,language),
        )
