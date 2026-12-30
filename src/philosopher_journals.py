"""Owner-scoped guided journal service, intentionally separate from core journals.

All owner/profile identifiers must come from authenticated server context.
No publication, privacy changes, provider calls or model access occurs here.
Conversational journals can be configured, but paid reply execution remains off
until the separate credit reservation and provider layer is installed.
"""
import re
from psycopg.rows import dict_row

from philosopher_catalog import CatalogUnavailable, _approved, asset_key


class JournalStateError(ValueError):
    pass


def _owned_entry(cur, owner_id, profile_id, entry_id, lock=False):
    cur.execute(
        """SELECT e.id,e.journal_id,e.status,e.content,e.document_id
           FROM journal_entries e JOIN journals j ON j.id=e.journal_id
           JOIN profiles p ON p.id=j.profile_id
           WHERE e.id=%s AND p.id=%s AND p.owner_id=%s"""
        + (" FOR UPDATE OF e" if lock else ""),
        (entry_id,profile_id,owner_id),
    )
    row = cur.fetchone()
    if row is None:
        raise PermissionError("Journal entry not available.")
    if lock:
        # Use the same entry-before-journal lock order as ordinary entry saves.
        # Prevent two sessions in the same journal issuing the same question.
        cur.execute("SELECT id FROM journals WHERE id=%s FOR UPDATE", (row["journal_id"],))
    return row


def _require_draft(entry):
    if entry["status"] != "draft" or entry["content"] != "" or entry["document_id"] is not None:
        raise JournalStateError("A new empty draft is required for a guided transcript.")


def configure_journal(conn, owner_id, profile_id, journal_id, philosopher_id, mode, language):
    if mode not in ("guided","conversational"):
        raise ValueError("Invalid journaling mode.")
    asset_key("questions",language)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT j.id FROM journals j JOIN profiles p ON p.id=j.profile_id
               WHERE j.id=%s AND p.id=%s AND p.owner_id=%s FOR UPDATE OF j""",
            (journal_id,profile_id,owner_id),
        )
        if cur.fetchone() is None:
            raise PermissionError("Journal not available.")
        _approved(cur,philosopher_id,lock=True)
        cur.execute(
            """SELECT philosopher_id,mode,language FROM journal_philosophy_guides
               WHERE journal_id=%s""",(journal_id,),
        )
        existing = cur.fetchone()
        expected = {"philosopher_id":philosopher_id,"mode":mode,"language":language}
        if existing is not None:
            if existing != expected:
                raise JournalStateError("Existing philosopher journal configuration cannot be overwritten.")
            return existing
        cur.execute("SELECT 1 FROM journal_entries WHERE journal_id=%s LIMIT 1",(journal_id,))
        if cur.fetchone() is not None:
            raise JournalStateError("An existing written journal cannot be converted.")
        cur.execute(
            """INSERT INTO journal_philosophy_guides (journal_id,philosopher_id,mode,language)
               VALUES (%s,%s,%s,%s)""",
            (journal_id,philosopher_id,mode,language),
        )
        return expected


def _session(cur, entry_id):
    cur.execute(
        """SELECT entry_id,philosopher_id,mode,language,state
           FROM journal_philosophy_conversations WHERE entry_id=%s""",
        (entry_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise JournalStateError("No philosopher conversation exists.")
    return row


def _turns(cur, entry_id):
    cur.execute(
        """SELECT sequence,role,source,mode,content,question_id,created_utc
           FROM journal_philosophy_turns WHERE entry_id=%s ORDER BY sequence""",
        (entry_id,),
    )
    return cur.fetchall()


def _next_question(cur, journal_id, session, *, lock=True):
    # Lock the approved catalog and bank so a concurrent administrative
    # rejection cannot race a new question. Existing transcripts remain readable.
    _approved(cur,session["philosopher_id"],lock=lock)
    cur.execute(
        """SELECT 1 FROM philosopher_assets
           WHERE philosopher_id=%s AND kind='questions' AND language=%s
             AND state='ready' AND review_state='approved'""" + (" FOR SHARE" if lock else ""),
        (session["philosopher_id"],session["language"]),
    )
    if cur.fetchone() is None:
        raise CatalogUnavailable("Reviewed questions are not yet available.")
    cur.execute(
        """SELECT q.id,q.question FROM philosopher_questions q
           WHERE q.philosopher_id=%s AND q.language=%s
             AND NOT EXISTS (
                 SELECT 1 FROM journal_philosophy_turns t
                 JOIN journal_entries e ON e.id=t.entry_id
                 WHERE e.journal_id=%s AND t.question_id=q.id
             )
           ORDER BY q.ordinal LIMIT 1""",
        (session["philosopher_id"],session["language"],journal_id),
    )
    return cur.fetchone()


def _insert_turn(cur, session, sequence, role, source, content, question_id, token):
    cur.execute(
        """INSERT INTO journal_philosophy_turns
           (entry_id,philosopher_id,mode,language,sequence,role,source,content,question_id,request_token)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (session["entry_id"],session["philosopher_id"],session["mode"],session["language"],
         sequence,role,source,content,question_id,token),
    )


def _add_question(cur, journal_id, session, sequence):
    item = _next_question(cur,journal_id,session)
    if item is not None:
        _insert_turn(cur,session,sequence,"guide","curated",item["question"],item["id"],"q:"+str(sequence))
    return item is not None


def _snapshot(cur, session):
    turns = _turns(cur,session["entry_id"])
    waiting = bool(turns and turns[-1]["role"]=="guide")
    return {"session":session,"turns":turns,
            "awaiting_answer":session["state"]=="open" and waiting,
            "questions_exhausted":session["mode"]=="guided" and bool(turns) and not waiting}


def start_guided(conn, owner_id, profile_id, entry_id, *, resume_question=False):
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        entry = _owned_entry(cur,owner_id,profile_id,entry_id,lock=True)
        _require_draft(entry)
        cur.execute(
            """SELECT entry_id,philosopher_id,mode,language,state
               FROM journal_philosophy_conversations WHERE entry_id=%s""",
            (entry_id,),
        )
        existing = cur.fetchone()
        if existing is not None:
            if existing["mode"]!="guided":
                raise JournalStateError("This is not a guided journal.")
            return _snapshot(cur,existing)
        cur.execute(
            """SELECT philosopher_id,mode,language FROM journal_philosophy_guides
               WHERE journal_id=%s""",(entry["journal_id"],),
        )
        config = cur.fetchone()
        if config is None or config["mode"]!="guided":
            raise JournalStateError("This journal is not configured for guided mode.")
        session = {"entry_id":entry_id,**config,"state":"open"}
        cur.execute(
            """INSERT INTO journal_philosophy_conversations (entry_id,philosopher_id,mode,language)
               VALUES (%s,%s,%s,%s)""",
            (entry_id,session["philosopher_id"],session["mode"],session["language"]),
        )
        resumed = False
        if resume_question:
            # A saved checkpoint can end with an unanswered curated prompt.
            # Copy that exact eligible question into the next checkpoint for
            # provenance; the thread renders the adjacent duplicate once.
            cur.execute(
                """SELECT t.role,t.source,t.question_id,t.content
                   FROM journal_philosophy_conversations c
                   JOIN journal_entries e ON e.id=c.entry_id
                   JOIN journal_philosophy_turns t ON t.entry_id=c.entry_id
                   WHERE e.journal_id=%s AND c.entry_id<>%s AND c.state='sealed'
                   ORDER BY c.created_utc DESC,c.entry_id DESC,t.sequence DESC LIMIT 1""",
                (entry["journal_id"],entry_id),
            )
            prior = cur.fetchone()
            if prior and prior["role"]=="guide" and prior["source"]=="curated":
                _approved(cur,session["philosopher_id"],lock=True)
                cur.execute(
                    """SELECT q.id FROM philosopher_questions q
                       JOIN philosopher_assets a ON a.philosopher_id=q.philosopher_id
                         AND a.kind='questions' AND a.language=q.language
                       WHERE q.id=%s AND q.philosopher_id=%s AND q.language=%s
                         AND a.state='ready' AND a.review_state='approved' FOR SHARE OF a""",
                    (prior["question_id"],session["philosopher_id"],session["language"]),
                )
                if cur.fetchone():
                    _insert_turn(cur,session,1,"guide","curated",prior["content"],prior["question_id"],"q:1")
                    resumed = True
        if not resumed and not _add_question(cur,entry["journal_id"],session,1):
            raise CatalogUnavailable("All available questions in this journal have been used.")
        return _snapshot(cur,session)


def validate_answer(text, request_token):
    if not isinstance(text,str) or not 1 <= len(text.strip()) <= 24000:
        raise ValueError("Answer is empty or too long.")
    if not isinstance(request_token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",request_token):
        raise ValueError("Invalid retry token.")
    return text.strip(),"u:"+request_token


def answer_guided(conn, owner_id, profile_id, entry_id, question_sequence, text, request_token):
    """Store a human answer and the next shared question in one transaction.

    Caller passes the displayed question sequence to reject stale-tab replies.
    Repeated request tokens never append another turn or consume another question.
    """
    text, token = validate_answer(text,request_token)
    if type(question_sequence) is not int or question_sequence < 1:
        raise ValueError("Invalid question sequence.")
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        entry = _owned_entry(cur,owner_id,profile_id,entry_id,lock=True)
        session = _session(cur,entry_id)
        if session["mode"]!="guided":
            raise JournalStateError("This is not a guided journal.")
        cur.execute(
            """SELECT sequence,content,role FROM journal_philosophy_turns
               WHERE entry_id=%s AND request_token=%s""",(entry_id,token),
        )
        prior = cur.fetchone()
        if prior is not None:
            if prior["role"]!="user" or prior["content"]!=text or prior["sequence"]!=question_sequence+1:
                raise JournalStateError("Retry token already used for a different answer.")
            return _snapshot(cur,session)
        _require_draft(entry)
        if session["state"]!="open":
            raise JournalStateError("Conversation is closed.")
        cur.execute(
            """SELECT sequence,role,source FROM journal_philosophy_turns
               WHERE entry_id=%s ORDER BY sequence DESC LIMIT 1""",(entry_id,),
        )
        last = cur.fetchone()
        if last is None or last["role"]!="guide" or last["source"]!="curated" or last["sequence"]!=question_sequence:
            raise JournalStateError("Question is no longer current.")
        _insert_turn(cur,session,question_sequence+1,"user","user",text,None,token)
        _add_question(cur,entry["journal_id"],session,question_sequence+2)
        return _snapshot(cur,session)


def read_conversation(conn, owner_id, profile_id, entry_id):
    with conn.cursor(row_factory=dict_row) as cur:
        _owned_entry(cur,owner_id,profile_id,entry_id)
        return _snapshot(cur,_session(cur,entry_id))


def human_journal_text(conn, owner_id, profile_id, entry_id):
    """Only the human responses: an input to a future explicit publish action.

    This does NOT update journal entries, publish, index, or change consent.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        _owned_entry(cur,owner_id,profile_id,entry_id)
        _session(cur,entry_id)
        cur.execute(
            """SELECT content FROM journal_philosophy_turns
               WHERE entry_id=%s AND role='user' AND source='user' ORDER BY sequence""",
            (entry_id,),
        )
        return "\n\n".join(row["content"] for row in cur.fetchall())
