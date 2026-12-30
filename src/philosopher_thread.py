"""One owner-scoped thread per philosopher book. No AI or publication calls."""
from psycopg.rows import dict_row
from philosopher_catalog import _approved, CatalogUnavailable
from philosopher_journals import (
    _owned_entry, _require_draft, _session, _snapshot, _add_question,
    _next_question, JournalStateError,
)

MODES = ("guided", "conversational")
PAGE = 80


def validate_mode(mode):
    if mode not in MODES:
        raise ValueError("Invalid journal mode.")
    return mode


def switch_mode(conn, owner_id, profile_id, entry_id, mode, expected_sequence):
    """Change only the active draft's composer, not any previous message."""
    validate_mode(mode)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        entry = _owned_entry(cur, owner_id, profile_id, entry_id, lock=True)
        _require_draft(entry)
        session = _session(cur, entry_id)
        if session["state"] != "open":
            raise JournalStateError("This reflection is already sealed.")
        cur.execute(
            """SELECT sequence,role,source FROM journal_philosophy_turns
               WHERE entry_id=%s ORDER BY sequence DESC LIMIT 1""", (entry_id,)
        )
        last = cur.fetchone()
        sequence = last["sequence"] if last else 0
        if expected_sequence != sequence:
            raise JournalStateError("Conversation changed. Refresh before switching.")
        if session["mode"] == mode:
            return _snapshot(cur, session)
        cur.execute(
            """SELECT 1 FROM philosopher_paid_turns
               WHERE entry_id=%s AND state IN ('reserved','running') LIMIT 1""", (entry_id,)
        )
        if cur.fetchone() is not None:
            raise JournalStateError("Wait for the current reply before switching modes.")
        figure = _approved(cur, session["philosopher_id"], lock=True)
        if mode == "conversational" and not figure["framework"].strip():
            raise CatalogUnavailable("Reviewed philosophy framework is unavailable.")
        replacement = {**session, "mode": mode}
        if mode == "guided" and not (last and last["role"] == "guide" and last["source"] == "curated"):
            if not _add_question(cur, entry["journal_id"], replacement, sequence + 1):
                raise CatalogUnavailable("All available guided questions have been used.")
        cur.execute("UPDATE journal_philosophy_conversations SET mode=%s WHERE entry_id=%s", (mode, entry_id))
        cur.execute("UPDATE journal_philosophy_guides SET mode=%s WHERE journal_id=%s", (mode, entry["journal_id"]))
        return _snapshot(cur, replacement)


def latest_entry(cur, journal_id):
    # Authorized caller has already verified book ownership.
    cur.execute(
        """SELECT c.entry_id,e.status,c.state
           FROM journal_philosophy_conversations c JOIN journal_entries e ON e.id=c.entry_id
           WHERE e.journal_id=%s ORDER BY c.created_utc DESC,c.entry_id DESC LIMIT 1""",
        (journal_id,),
    )
    return cur.fetchone()


def _is_question(turn):
    return bool(turn and turn["role"] == "guide" and (
        turn["source"] == "curated" or any(mark in turn["content"] for mark in "?？؟")
    ))


def opening_questions(cur, book, conversation, status, history):
    """Preview only. An explicit response rechecks the question under lock."""
    turns = conversation["turns"] if conversation else []
    recent = turns or history["turns"]
    last = recent[-1] if recent else None
    draft = status == "draft"
    if status not in (None, "draft", "published"):
        return {}
    if draft and (conversation["session"]["state"] != "open" or
                  conversation["session"]["mode"] != "conversational" or
                  (turns and last["role"] == "user") or _is_question(last)):
        return {}
    result = {}
    if _is_question(last):
        # Leave a prior AI question in the original transcript. The existing
        # privacy rules still control whether it can be sent back to the AI.
        result["conversational"] = {"resume": True}
        if last["source"] == "curated":
            result["guided"] = {"resume": True, "question_id": last["question_id"]}
            return result
    try:
        item = _next_question(cur, book["id"], book, lock=False)
    except CatalogUnavailable:
        return result  # Losing access to the bank must not hide past writing.
    if item:
        prompt = {"question_id": item["id"], "content": item["question"], "role": "guide"}
        if not draft:
            result["guided"] = prompt
        result.setdefault("conversational", prompt)
    return result


def accept_draft_opening(cur, entry, expected_sequence, question_id):
    """Append only to the locked, authorized draft the writer saw."""
    session = _session(cur, entry["id"])
    snapshot = _snapshot(cur, session)
    last = snapshot["turns"][-1] if snapshot["turns"] else None
    if session["state"] != "open" or session["mode"] != "conversational":
        raise JournalStateError("Conversation changed. Reopen the journal.")
    if last and last["sequence"] == expected_sequence + 1 and last["question_id"] == question_id:
        return snapshot  # Retried after a lost response.
    if ((last["sequence"] if last else 0) != expected_sequence or
            (last and last["role"] != "guide") or _is_question(last)):
        raise JournalStateError("Conversation changed. Reopen the journal.")
    if not _add_question(cur, entry["journal_id"], session, expected_sequence + 1):
        raise JournalStateError("Question unavailable. Reopen the journal.")
    snapshot = _snapshot(cur, session)
    if snapshot["turns"][-1]["question_id"] != question_id:
        raise JournalStateError("Question changed. Reopen the journal.")
    return snapshot


def older_turns(cur, journal_id, focus, before_entry=None, before_sequence=None):
    # Each page excludes the active segment; stable cursor refers to a turn in
    # the same authorized book. Group by segment creation then turn sequence.
    if (before_entry is None) != (before_sequence is None):
        raise ValueError("Incomplete history cursor.")
    params = [journal_id, focus]
    boundary = ""
    if before_entry is not None:
        cur.execute(
            """SELECT c.created_utc,c.entry_id,t.sequence
               FROM journal_philosophy_turns t
               JOIN journal_philosophy_conversations c ON c.entry_id=t.entry_id
               JOIN journal_entries e ON e.id=c.entry_id
               WHERE e.journal_id=%s AND c.entry_id=%s AND t.sequence=%s AND c.entry_id<>%s""",
            (journal_id,before_entry,before_sequence,focus),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("History changed. Reopen the conversation.")
        boundary = " AND (c.created_utc,c.entry_id,t.sequence)<(%s,%s,%s)"
        params.extend((row["created_utc"],row["entry_id"],row["sequence"]))
    params.append(PAGE + 1)
    cur.execute(
        """SELECT t.entry_id,t.sequence,t.role,t.source,t.mode,t.question_id,t.content,t.created_utc
           FROM journal_philosophy_turns t
           JOIN journal_philosophy_conversations c ON c.entry_id=t.entry_id
           JOIN journal_entries e ON e.id=c.entry_id
           WHERE e.journal_id=%s AND c.entry_id<>%s""" + boundary +
        " ORDER BY c.created_utc DESC,c.entry_id DESC,t.sequence DESC LIMIT %s", tuple(params)
    )
    rows = cur.fetchall()
    more = len(rows) > PAGE
    rows = list(reversed(rows[:PAGE]))
    cursor = {"entry_id": rows[0]["entry_id"], "sequence": rows[0]["sequence"]} if more else None
    return {"turns": rows, "before": cursor}
