"""Authenticated API for the optional philosophical journal feature.

Existing written journal publishing remains unchanged. The finish action seals
the transcript and returns ONLY human responses to the ordinary save endpoint.
No learning, indexing, or model functions are called by this blueprint.
"""
import os
import re
from hashlib import sha256
from io import BytesIO
from datetime import date, datetime
from uuid import NAMESPACE_URL, uuid5

from flask import Blueprint, jsonify, request, session, url_for, send_file
from flask_login import current_user, login_required
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from database import database_connection
from journal_db import DEFAULT_DESIGN
from philosopher_catalog import CatalogUnavailable, _approved, asset_key
from philosopher_journals import (
    JournalStateError, configure_journal, start_guided, answer_guided,
    read_conversation, human_journal_text, _owned_entry, _require_draft, _session,
)
from philosopher_conversation import (
    CreditsUnavailable, start_conversational, send_paid_turn, credit_status,
    cancel_reserved_turn,
)

from philosopher_thread import (
    validate_mode, switch_mode, latest_entry, older_turns, opening_questions,
    accept_draft_opening,
)

philosopher_journal_bp = Blueprint(
    "philosopher_journals", __name__, url_prefix="/api/philosopher-journals"
)


def _enabled():
    return os.environ.get("LEGACY_PHILOSOPHER_JOURNALS_ENABLED", "").lower() == "true"


@philosopher_journal_bp.app_context_processor
def philosopher_ui_config():
    return {"philosopher_journals_enabled": _enabled()}


def _json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _ok(status=200, **data):
    return jsonify(success=True, **_json_value(data)), status


def _error(message, status):
    return jsonify(success=False, error=message), status


@philosopher_journal_bp.before_request
def _feature_gate():
    if not _enabled():
        return _error("Philosopher journals are not enabled.", 404)


@philosopher_journal_bp.after_request
def _private_response(response):
    response.headers["Cache-Control"] = "private, max-age=300" if (
        request.endpoint == "philosopher_journals.portrait" and response.status_code == 200
    ) else "private, no-store"
    return response


@philosopher_journal_bp.errorhandler(PermissionError)
def _access_error(exc):
    if isinstance(exc, CreditsUnavailable):
        return _error("No philosophical conversation credits remaining.", 402)
    # Explicit provider-consent errors may be displayed to the owner, but
    # guessed resource IDs do not disclose whether another account owns them.
    return _error("Access denied or required AI consent is unavailable.", 403)


@philosopher_journal_bp.errorhandler(ValueError)
def _validation_error(exc):
    status = 409 if isinstance(exc, (JournalStateError, CatalogUnavailable)) else 400
    return _error(str(exc), status)


def _identity():
    owner_id = current_user.get_id()
    profile_id = session.get("profile_id")
    if not owner_id or not isinstance(profile_id, str) or not profile_id:
        raise PermissionError("Profile access denied.")
    return owner_id, profile_id


def _profile(cur, owner_id, profile_id, writing=False, lock=False):
    # Same authenticated profile ownership and master journal consent, without
    # retrieving the entire personality/profile document for navigation.
    cur.execute(
        """SELECT id, display_name, profile_data->'consent'->'has_consent' AS has_consent
           FROM profiles WHERE id=%s AND owner_id=%s"""
        + (" FOR SHARE" if lock else ""),
        (profile_id, owner_id),
    )
    row = cur.fetchone()
    if row is None or (writing and row["has_consent"] is not True):
        raise PermissionError("Profile access denied or consent required.")
    return row


def default_book_title(display_name, philosopher_id, philosopher_name):
    first_name = (display_name or "").strip().split()
    first_name = first_name[0] if first_name else "My reflections"
    short_name = "Musashi" if philosopher_id == "miyamoto-musashi" or philosopher_name.casefold() == "miyamoto musashi" else philosopher_name
    # The existing title limit applies to the suggested name too.
    return (first_name + " and " + short_name)[:200]


def _token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise ValueError("A valid request token is required.")
    return value


def _sequence(value, minimum=0):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}", value):
        raise ValueError("Invalid conversation sequence.")
    result = int(value)
    if result < minimum:
        raise ValueError("Invalid conversation sequence.")
    return result


def _id(kind, owner_id, parent_id, token):
    # Deterministic per authenticated account + parent + random client token:
    # double-clicks do not create duplicate books or entries. Ownership is
    # always checked separately; identifiers are not access credentials.
    return uuid5(NAMESPACE_URL, "legacy-philosopher:" + kind + ":" + owner_id + ":" + parent_id + ":" + token).hex


def _book(cur, owner_id, profile_id, journal_id, lock=False):
    cur.execute(
        """SELECT j.id,j.title,j.subtitle,j.created_utc,j.updated_utc,
                  g.philosopher_id,g.mode,g.language,p.display_name AS philosopher_name,
                  p.review_state AS philosopher_state
           FROM journals j JOIN journal_philosophy_guides g ON g.journal_id=j.id
           JOIN profiles owner ON owner.id=j.profile_id
           JOIN philosopher_catalog p ON p.id=g.philosopher_id
           WHERE j.id=%s AND owner.id=%s AND owner.owner_id=%s"""
        + (" FOR UPDATE OF j" if lock else ""),
        (journal_id, profile_id, owner_id),
    )
    row = cur.fetchone()
    if row is None:
        raise PermissionError("Journal access denied.")
    return row


def _transcript_jobs(cur, owner_id, entry_id):
    cur.execute(
        """SELECT id,state,expected_sequence,answer_sequence,created_utc
           FROM philosopher_paid_turns WHERE user_id=%s AND entry_id=%s
           ORDER BY created_utc,id""",
        (owner_id, entry_id),
    )
    return cur.fetchall()


@philosopher_journal_bp.get("/catalog")
@login_required
def catalog():
    owner_id, profile_id = _identity()
    language = request.args.get("language", "en")
    asset_key("questions", language)
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
            cur.execute(
                """SELECT p.id,p.display_name,p.death_year,
                          (btrim(p.framework)<>'') AS conversational_ready,
                          EXISTS (
                            SELECT 1 FROM philosopher_assets a
                            WHERE a.philosopher_id=p.id AND a.kind='questions'
                              AND a.language=%s AND a.state='ready' AND a.review_state='approved'
                          ) AS guided_ready,
                          EXISTS (
                            SELECT 1 FROM philosopher_assets a
                            WHERE a.philosopher_id=p.id AND a.kind='portrait'
                              AND a.language='und' AND a.state='ready' AND a.review_state='approved'
                              AND a.portrait_data IS NOT NULL
                          ) AS portrait_ready
                   FROM philosopher_catalog p WHERE p.review_state='approved'
                   ORDER BY p.display_name,p.id""",
                (language,),
            )
            figures = cur.fetchall()
    return _ok(figures=figures, language=language,
               paid_enabled=os.environ.get("LEGACY_PHILOSOPHER_PAID_ENABLED", "").lower()=="true")


@philosopher_journal_bp.get("/books")
@login_required
def books():
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
            cur.execute(
                """SELECT j.id,j.title,j.subtitle,j.created_utc,j.updated_utc,
                          g.philosopher_id,g.mode,g.language,p.display_name AS philosopher_name,
                          EXISTS (
                            SELECT 1 FROM philosopher_assets a
                            WHERE a.philosopher_id=p.id AND a.kind='portrait' AND a.language='und'
                            AND a.state='ready' AND a.review_state='approved' AND a.portrait_data IS NOT NULL
                            AND p.review_state='approved'
                          ) AS portrait_ready,
                          (SELECT COUNT(*) FROM journal_entries e WHERE e.journal_id=j.id) AS entry_count
                   FROM journals j JOIN journal_philosophy_guides g ON g.journal_id=j.id
                   JOIN profiles owner ON owner.id=j.profile_id
                   JOIN philosopher_catalog p ON p.id=g.philosopher_id
                   WHERE owner.id=%s AND owner.owner_id=%s
                   ORDER BY j.updated_utc DESC,j.id""",
                (profile_id, owner_id),
            )
            return _ok(books=cur.fetchall(), paid_enabled=os.environ.get("LEGACY_PHILOSOPHER_PAID_ENABLED", "").lower()=="true")


@philosopher_journal_bp.post("/books")
@login_required
def create_book():
    owner_id, profile_id = _identity()
    philosopher_id = request.form.get("philosopher_id", "")
    mode = request.form.get("mode", "")
    language = request.form.get("language", "en")
    token = _token(request.form.get("request_token"))
    asset_key("questions", language)
    if mode not in ("guided", "conversational"):
        raise ValueError("Invalid journaling mode.")
    journal_id = _id("book", owner_id, profile_id, token)
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            profile = _profile(cur, owner_id, profile_id, writing=True, lock=True)
            figure = _approved(cur, philosopher_id, lock=True)
            title = request.form.get("title", "").strip() or default_book_title(
                profile["display_name"], philosopher_id, figure["display_name"]
            )
            subtitle = request.form.get("subtitle", "").strip()
            if len(title)>200 or len(subtitle)>500:
                raise ValueError("Journal title or subtitle is too long.")
            if mode=="guided":
                cur.execute(
                    """SELECT 1 FROM philosopher_assets a WHERE a.philosopher_id=%s
                       AND a.kind='questions' AND a.language=%s
                       AND a.state='ready' AND a.review_state='approved' FOR SHARE""",
                    (philosopher_id,language),
                )
                if cur.fetchone() is None:
                    raise CatalogUnavailable("Reviewed questions are not available.")
            elif not figure["framework"].strip():
                raise CatalogUnavailable("Reviewed philosophical framework is not available.")
            # One atomic create+configure operation. The ordinary journal table
            # and its default design are reused; no separate journal copy.
            cur.execute(
                """INSERT INTO journals (id,profile_id,title,subtitle,design,ai_default_enabled)
                   VALUES (%s,%s,%s,%s,%s,TRUE) ON CONFLICT (id) DO NOTHING RETURNING id""",
                (journal_id, profile_id, title, subtitle, Jsonb(DEFAULT_DESIGN)),
            )
            created = cur.fetchone() is not None
            if created:
                configure_journal(conn, owner_id, profile_id, journal_id, philosopher_id, mode, language)
            book = _book(cur, owner_id, profile_id, journal_id)
            if not created and (
                book["philosopher_id"],book["mode"],book["language"],book["title"],book["subtitle"]
            ) != (philosopher_id,mode,language,title,subtitle):
                raise JournalStateError("Request token already used for a different book.")
    return _ok(201 if created else 200, book=book)


@philosopher_journal_bp.get("/portraits/<philosopher_id>")
@login_required
def portrait(philosopher_id):
    owner_id, profile_id = _identity()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", philosopher_id) or len(philosopher_id)>160:
        return _error("Portrait unavailable.", 404)
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
            cur.execute(
                """SELECT a.portrait_data, a.mime_type, a.sha256, a.byte_size
                   FROM philosopher_assets a JOIN philosopher_catalog p ON p.id=a.philosopher_id
                   WHERE p.id=%s AND p.review_state='approved' AND a.kind='portrait'
                   AND a.language='und' AND a.state='ready' AND a.review_state='approved'
                   AND a.portrait_data IS NOT NULL""",
                (philosopher_id,),
            )
            row = cur.fetchone()
    if not row:
        return _error("Portrait unavailable.", 404)
    data = bytes(row["portrait_data"])
    if (len(data)!=row["byte_size"] or len(data)>10_000_000 or
        sha256(data).hexdigest()!=row["sha256"] or
        row["mime_type"] not in ("image/png","image/jpeg","image/webp")):
        return _error("Portrait unavailable.", 404)
    response = send_file(BytesIO(data), mimetype=row["mime_type"],
                         as_attachment=False, max_age=0, conditional=False, etag=False)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@philosopher_journal_bp.post("/books/<journal_id>/rename")
@login_required
def rename_book(journal_id):
    owner_id, profile_id = _identity()
    title = request.form.get("title", "").strip()
    if not title or len(title)>200:
        raise ValueError("Enter a journal title of 1 to 200 characters.")
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True, lock=True)
            book = _book(cur, owner_id, profile_id, journal_id, lock=True)
            if book["title"] != title:
                cur.execute("UPDATE journals SET title=%s, updated_utc=NOW() WHERE id=%s",
                            (title, journal_id))
            book = _book(cur, owner_id, profile_id, journal_id)
    return _ok(book=book)


@philosopher_journal_bp.get("/books/<journal_id>")
@login_required
def book_detail(journal_id):
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
            book = _book(cur, owner_id, profile_id, journal_id)
            cur.execute(
                """SELECT e.id,e.title,e.entry_date,e.status,e.updated_utc,e.ai_preference,
                          c.state AS conversation_state
                   FROM journal_entries e LEFT JOIN journal_philosophy_conversations c ON c.entry_id=e.id
                   WHERE e.journal_id=%s ORDER BY e.updated_utc DESC,e.id""",
                (journal_id,),
            )
            return _ok(book=book, entries=cur.fetchall())


@philosopher_journal_bp.get("/books/<journal_id>/thread")
@login_required
def book_thread(journal_id):
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            profile = _profile(cur, owner_id, profile_id)
            book = _book(cur, owner_id, profile_id, journal_id)
            focus = request.args.get("focus")
            before = request.args.get("before_entry")
            sequence = request.args.get("before_sequence")
            if focus is not None:
                owned = _owned_entry(cur, owner_id, profile_id, focus)
                if owned["journal_id"] != journal_id:
                    raise PermissionError("Thread unavailable.")
                _session(cur, focus)
                return _ok(history=older_turns(cur,journal_id,focus,before,_sequence(sequence,1) if sequence is not None else None))
            latest = latest_entry(cur,journal_id)
            conversation, status, jobs, history = None, None, [], {"turns": [], "before": None}
            if latest:
                entry_id, status = latest["entry_id"], latest["status"]
                conversation = read_conversation(conn,owner_id,profile_id,entry_id)
                jobs = _transcript_jobs(cur,owner_id,entry_id)
                history = older_turns(cur,journal_id,entry_id)
            openings = {}
            if (request.args.get("opening") == "1" and profile["has_consent"] is True
                    and book["philosopher_state"] == "approved"
                    and not any(job["state"] in ("reserved", "running") for job in jobs)):
                openings = opening_questions(cur, book, conversation, status, history)
            return _ok(mode=book["mode"],conversation=conversation,entry_status=status,
                       paid_requests=jobs,history=history,openings=openings)


@philosopher_journal_bp.post("/entries/<entry_id>/mode")
@login_required
def change_mode(entry_id):
    owner_id, profile_id = _identity()
    mode = validate_mode(request.form.get("mode"))
    if mode == "conversational" and os.environ.get("LEGACY_PHILOSOPHER_PAID_ENABLED", "").lower() != "true":
        raise PermissionError("Paid philosopher conversations are disabled.")
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            _profile(cur,owner_id,profile_id,writing=True,lock=True)
            snapshot = switch_mode(conn,owner_id,profile_id,entry_id,mode,_sequence(request.form.get("sequence")))
            return _ok(conversation=snapshot,paid_requests=_transcript_jobs(cur,owner_id,entry_id))


@philosopher_journal_bp.post("/books/<journal_id>/entries")
@login_required
def create_entry(journal_id):
    owner_id, profile_id = _identity()
    entry_id = _id("entry", owner_id, journal_id, _token(request.form.get("request_token")))
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True, lock=True)
            thread_request = request.form.get("thread") == "true"
            opening_id = request.form.get("opening_id") if thread_request else None
            opening_from = request.form.get("opening_from") if thread_request else None
            draft = None
            if opening_id and opening_from and "sequence" in request.form:
                # Match the entry-before-journal lock order used for answers.
                draft = _owned_entry(cur, owner_id, profile_id, opening_from, lock=True)
                if draft["journal_id"] != journal_id:
                    raise PermissionError("Entry unavailable.")
                _require_draft(draft)
            book = _book(cur, owner_id, profile_id, journal_id, lock=True)
            latest = None
            if thread_request:
                mode = validate_mode(request.form.get("mode") or book["mode"])
                if mode == "conversational" and os.environ.get("LEGACY_PHILOSOPHER_PAID_ENABLED","").lower() != "true":
                    raise PermissionError("Paid philosopher conversations are disabled.")
                latest = latest_entry(cur,journal_id)
                if draft:
                    if mode != "conversational" or not latest or latest["entry_id"] != opening_from:
                        raise JournalStateError("Conversation changed. Reopen the journal.")
                    return _ok(conversation=accept_draft_opening(
                        cur, draft, _sequence(request.form.get("sequence")), opening_id,
                    ))
                if opening_from is not None:
                    current = latest["entry_id"] if latest else ""
                    if current != opening_from and current != entry_id:
                        raise JournalStateError("Conversation changed. Reopen the journal.")
                if latest and latest["status"] != "published":
                    # Resume the newest unfinished draft; never silently create
                    # a second draft because a request was retried or a tab stale.
                    return _ok(conversation=read_conversation(conn,owner_id,profile_id,latest["entry_id"]))
                cur.execute("UPDATE journal_philosophy_guides SET mode=%s WHERE journal_id=%s", (mode,journal_id))
                book["mode"] = mode
            # New draft and its initial transcript are created atomically.
            cur.execute(
                """INSERT INTO journal_entries (id,journal_id) VALUES (%s,%s)
                   ON CONFLICT (id) DO NOTHING RETURNING id""",
                (entry_id,journal_id),
            )
            created = cur.fetchone() is not None
            if created:
                starter = start_guided if book["mode"]=="guided" else start_conversational
                if thread_request and latest and book["mode"] == "conversational":
                    snapshot = starter(conn, owner_id, profile_id, entry_id, with_opening=bool(opening_id))
                elif thread_request and latest and book["mode"] == "guided":
                    snapshot = starter(conn,owner_id,profile_id,entry_id,resume_question=True)
                else:
                    snapshot = starter(conn, owner_id, profile_id, entry_id)
                if opening_id and (not snapshot["turns"] or snapshot["turns"][0]["question_id"] != opening_id):
                    raise JournalStateError("Question changed. Reopen the journal.")
                cur.execute("UPDATE journals SET updated_utc=NOW() WHERE id=%s",(journal_id,))
            else:
                entry = _owned_entry(cur, owner_id, profile_id, entry_id)
                if entry["journal_id"]!=journal_id:
                    raise PermissionError("Entry unavailable.")
                snapshot = read_conversation(conn, owner_id, profile_id, entry_id)
    return _ok(201 if created else 200, conversation=snapshot)


@philosopher_journal_bp.get("/entries/<entry_id>")
@login_required
def entry_detail(entry_id):
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
            entry = _owned_entry(cur, owner_id, profile_id, entry_id)
            snapshot = read_conversation(conn, owner_id, profile_id, entry_id)
            jobs = _transcript_jobs(cur, owner_id, entry_id)
            return _ok(conversation=snapshot, entry_status=entry["status"], paid_requests=jobs)


@philosopher_journal_bp.post("/entries/<entry_id>/answer")
@login_required
def answer(entry_id):
    owner_id, profile_id = _identity()
    question_sequence = _sequence(request.form.get("sequence"), 1)
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True, lock=True)
            snapshot = answer_guided(
                conn, owner_id, profile_id, entry_id, question_sequence,
                request.form.get("text", ""), _token(request.form.get("request_token")),
            )
    return _ok(conversation=snapshot)


@philosopher_journal_bp.get("/credits")
@login_required
def credits():
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
        return _ok(credits=credit_status(conn, owner_id))


@philosopher_journal_bp.post("/entries/<entry_id>/reply")
@login_required
def reply(entry_id):
    owner_id, profile_id = _identity()
    # The paid service checks feature configuration, ownership, both remote
    # consent switches, current journal permission, and credits again.
    # The service releases its connection before each external call.
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True)
    job = send_paid_turn(
        database_connection, owner_id, profile_id, entry_id,
        _sequence(request.form.get("sequence")), request.form.get("text", ""),
        _token(request.form.get("request_token")),
        confirmed=request.form.get("confirmed")=="true",
        retry_failed=request.form.get("retry_failed")=="true",
    )
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
        snapshot = read_conversation(conn, owner_id, profile_id, entry_id)
        balance = credit_status(conn, owner_id)
    return _ok(job=job, conversation=snapshot, credits=balance)


@philosopher_journal_bp.post("/entries/<entry_id>/cancel/<job_id>")
@login_required
def cancel(entry_id, job_id):
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        job = cancel_reserved_turn(conn, owner_id, profile_id, entry_id, job_id)
        balance = credit_status(conn, owner_id)
    return _ok(job=job, credits=balance)


@philosopher_journal_bp.get("/entries/<entry_id>/journal-preview")
@login_required
def preview(entry_id):
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id)
        content = human_journal_text(conn, owner_id, profile_id, entry_id)
    return _ok(content=content)


@philosopher_journal_bp.post("/entries/<entry_id>/finish")
@login_required
def finish(entry_id):
    """Explicit, idempotent human-only handoff to the ORIGINAL save endpoint.

    The client must then POST the returned content/title/publish=true and its
    existing CSRF token to save_url. That existing route alone handles privacy,
    publication, indexing, and learning. If the save request fails, the sealed
    transcript is still present and can be handed off again without generation.
    """
    owner_id, profile_id = _identity()
    with database_connection() as conn:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True, lock=True)
            entry = _owned_entry(cur, owner_id, profile_id, entry_id, lock=True)
            conversation = _session(cur, entry_id)
            if entry["status"]=="published":
                if conversation["state"]!="sealed":
                    raise JournalStateError("Entry was published outside the conversation workflow.")
                return _ok(already_published=True)
            if conversation["state"]=="open":
                _require_draft(entry)
                cur.execute(
                    """SELECT 1 FROM philosopher_paid_turns
                       WHERE entry_id=%s AND state IN ('reserved','running') LIMIT 1""",
                    (entry_id,),
                )
                if cur.fetchone() is not None:
                    raise JournalStateError("A conversational reply is still pending.")
            content = human_journal_text(conn, owner_id, profile_id, entry_id)
            if not content.strip():
                raise JournalStateError("Write a reflection before finishing.")
            if len(content)>250000:
                raise JournalStateError("Journal entry exceeds the existing entry size limit.")
            if conversation["state"]=="open":
                cur.execute(
                    """UPDATE journal_philosophy_conversations SET state='sealed',sealed_utc=NOW()
                       WHERE entry_id=%s AND state='open'""",
                    (entry_id,),
                )
            # Do not overwrite a previously edited draft without the user's
            # involvement. The client can open it in the ordinary editor.
            if entry["content"] and entry["content"]!=content:
                return _ok(already_published=False, existing_draft=True,
                           entry_id=entry_id, save_url=url_for("written_journal.save_entry",entry_id=entry_id))
            return _ok(already_published=False,existing_draft=False,content=content,
                       entry_id=entry_id,save_url=url_for("written_journal.save_entry",entry_id=entry_id))


@philosopher_journal_bp.post("/resolve")
@login_required
def resolve_historical_philosopher():
    """Explicit public-name lookup: no paid calls, no account content sent."""
    from philosopher_catalog_preparation import resolve_figure, NameSuggestions
    owner_id, profile_id = _identity()

    def authorize(conn):
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True)

    try:
        figure = resolve_figure(database_connection, request.form.get("name", ""), authorize)
    except NameSuggestions as exc:
        return _ok(figure=None, suggestions=exc.names)
    return _ok(figure=figure, suggestions=[])


@philosopher_journal_bp.post("/prepare")
@login_required
def prepare_historical_philosopher():
    """One explicit preparation step per missing shared asset."""
    from philosopher_catalog_preparation import prepare_asset
    owner_id, profile_id = _identity()

    def authorize(conn):
        with conn.cursor(row_factory=dict_row) as cur:
            _profile(cur, owner_id, profile_id, writing=True)

    result = prepare_asset(
        database_connection, request.form.get("philosopher_id", ""),
        request.form.get("kind", ""), authorize,
        confirmed=request.form.get("confirmed") == "true",
    )
    # Asset state is application data, never an HTTP status line.
    return jsonify(success=True, **_json_value(result)), 200
