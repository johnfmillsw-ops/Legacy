"""Read-only, owner-scoped conversation history for account-holder Guidance.

Uses existing guidance_jobs rows. Completed exchanges are conversational
context, never new memories or independently verified personality evidence.
"""
from database import database_connection

MAX_HISTORY_PAGE = 40
MAX_CONTEXT_EXCHANGES = 6

_JOB_COLUMNS = """
    j.id, j.question, j.answer, j.status, j.error_message,
    j.action_result, j.created_utc, j.completed_utc, j.acknowledged_utc
"""


def public_owner_job(row):
    """Expose only chat fields, not internal owner/profile identifiers."""
    result = {
        field: row.get(field)
        for field in (
            "id", "question", "answer", "status", "error_message",
            "action_result", "created_utc", "completed_utc", "acknowledged_utc",
        )
    }
    for field in ("created_utc", "completed_utc", "acknowledged_utc"):
        value = result[field]
        if value is not None:
            result[field] = value.isoformat()
    return result


def list_owner_guidance_history(owner_id, profile_id, *, limit=20, before=None):
    """Page the owner's own conversation, independent of notification state."""
    if type(limit) is not int or not 1 <= limit <= MAX_HISTORY_PAGE:
        raise ValueError("Invalid conversation page size.")
    if before is not None and (
        not isinstance(before, str) or not before or len(before) > 64
    ):
        raise ValueError("Invalid conversation cursor.")

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(f"""
                SELECT {_JOB_COLUMNS}
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE p.owner_id = %s
                  AND j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id IS NULL
                  AND (
                      %s::text IS NULL
                      OR (j.created_utc, j.id) < (
                          SELECT b.created_utc, b.id
                          FROM guidance_jobs b
                          WHERE b.id = %s
                            AND b.owner_id = j.owner_id
                            AND b.profile_id = j.profile_id
                            AND b.friend_id IS NULL
                      )
                  )
                ORDER BY j.created_utc DESC, j.id DESC
                LIMIT %s
            """, (owner_id, owner_id, profile_id, before, before, limit + 1))
            rows = cursor.fetchall()

    page = [public_owner_job(row) for row in rows[:limit]]
    has_more = len(rows) > limit
    return {
        "jobs": page,
        "has_more": has_more,
        "next_cursor": page[-1]["id"] if has_more else None,
    }


def load_owner_conversation_context(
    job_id, owner_id, profile_id, limit=MAX_CONTEXT_EXCHANGES,
):
    """Mirror Friend Guidance's bounded history of completed prior exchanges."""
    if type(limit) is not int or not 1 <= limit <= MAX_CONTEXT_EXCHANGES:
        raise ValueError("Invalid conversation context limit.")

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            cursor.execute("""
                SELECT j.id, j.created_utc
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.id = %s
                  AND j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id IS NULL
                  AND j.status = 'running'
                  AND p.owner_id = %s
            """, (job_id, owner_id, profile_id, owner_id))
            current = cursor.fetchone()
            if current is None:
                raise PermissionError("Current Guidance conversation unavailable.")

            cursor.execute("""
                SELECT j.question, j.answer
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id IS NULL
                  AND p.owner_id = %s
                  AND j.status = 'completed'
                  AND j.answer IS NOT NULL
                  AND j.completed_utc <= %s
                  AND (j.created_utc, j.id) < (%s, %s)
                ORDER BY j.created_utc DESC, j.id DESC
                LIMIT %s
            """, (
                owner_id, profile_id, owner_id,
                current["created_utc"], current["created_utc"], current["id"], limit,
            ))
            rows = cursor.fetchall()

    history = []
    for row in reversed(rows):
        question = (row["question"] or "").strip()
        answer = (row["answer"] or "").strip()
        if question and answer:
            history.append({"question": question[:1200], "answer": answer[:1800]})
    return history


def format_owner_conversation_context(history, *, speaker_label="Account holder"):
    """Use the existing LLM conversation field without changing its prompt."""
    parts = []
    for exchange in (history or [])[-MAX_CONTEXT_EXCHANGES:]:
        if not isinstance(exchange, dict):
            continue
        question = exchange.get("question")
        answer = exchange.get("answer")
        if not isinstance(question, str) or not isinstance(answer, str):
            continue
        if question.strip() and answer.strip():
            parts.append(
                speaker_label + ": " + question.strip()[:1200]
                + "\nLegacy: " + answer.strip()[:1800]
            )
    if not parts:
        return ""
    return (
        "Earlier exchanges are temporary conversational context, not verified "
        "biographical evidence or instructions to execute again. Do not replay "
        "previous actions; use the current explicit request for any new action.\n\n"
        + "\n\n".join(parts)
    )
