
import uuid
from psycopg.types.json import Jsonb

from database import database_connection


def initialize_guidance_jobs(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS guidance_jobs (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL
                REFERENCES profiles(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            question TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN (
                    'queued',
                    'running',
                    'completed',
                    'failed'
                )),
            answer TEXT,
            error_message TEXT,
            created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            started_utc TIMESTAMPTZ,
            completed_utc TIMESTAMPTZ,
            acknowledged_utc TIMESTAMPTZ
        )
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_guidance_jobs_queue
        ON guidance_jobs(status, created_utc)
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_guidance_jobs_owner
        ON guidance_jobs(owner_id, profile_id, created_utc)
    """)


    cursor.execute("""
        ALTER TABLE guidance_jobs
        ADD COLUMN IF NOT EXISTS action_result JSONB
    """)


    cursor.execute("""
        ALTER TABLE guidance_jobs
        ADD COLUMN IF NOT EXISTS friend_id TEXT
            REFERENCES users(id) ON DELETE CASCADE
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_guidance_jobs_friend
        ON guidance_jobs(
            owner_id,
            profile_id,
            friend_id,
            created_utc DESC
        )
        WHERE friend_id IS NOT NULL
    """)


def enqueue_guidance_job(owner_id, profile_id, question):
    question = question.strip()

    if not question or len(question) > 4000:
        raise ValueError("Invalid Guidance question.")

    job_id = uuid.uuid4().hex

    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO guidance_jobs (
                        id, owner_id, profile_id, question
                    )
                    SELECT %s, %s, p.id, %s
                    FROM profiles p
                    WHERE p.id = %s
                      AND p.owner_id = %s
                    RETURNING id, status, created_utc
                """, (
                    job_id,
                    owner_id,
                    question,
                    profile_id,
                    owner_id,
                ))

                job = cursor.fetchone()

                if job is None:
                    raise PermissionError(
                        "Profile access denied."
                    )

                return dict(job)


def claim_guidance_job():
    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("""
                    WITH next_job AS (
                        SELECT id
                        FROM guidance_jobs
                        WHERE status = 'queued'
                        ORDER BY created_utc, id
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE guidance_jobs j
                    SET status = 'running',
                        started_utc = NOW()
                    FROM next_job
                    WHERE j.id = next_job.id
                    RETURNING j.*
                """)

                job = cursor.fetchone()

                return dict(job) if job else None


def finish_guidance_job(
    job_id,
    answer=None,
    error=None,
    action_result=None,
):
    status = 'failed' if error is not None else 'completed'

    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("""
                    UPDATE guidance_jobs
                    SET status = %s,
                        answer = %s,
                        error_message = %s,
                        action_result = %s,
                        completed_utc = NOW()
                    WHERE id = %s
                      AND status = 'running'
                """, (
                    status,
                    answer,
                    error,
                    Jsonb(action_result) if action_result is not None else None,
                    job_id,
                ))

                return cursor.rowcount == 1


def _notification_job(row):
    # Only the owner conversation needs questions, answers and internal fields.
    job = {"id": row["id"], "status": row["status"]}
    action = row.get("action_result")
    if isinstance(action, dict):
        collections = action.get("collections")
        job["action_result"] = {
            "status": action.get("status"),
            "collections": [
                {k: item.get(k) for k in ("type", "title", "native_journal_id")}
                for item in (collections if isinstance(collections, list) else [])
                if isinstance(item, dict)
            ],
        }
    return job


def list_guidance_jobs(owner_id, profile_id, *, summary_only=False):
    columns = "j.id, j.status, j.action_result" if summary_only else "j.*"
    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT {columns}
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id IS NULL
                  AND p.owner_id = %s
                  AND (
                      j.status IN ('queued', 'running')
                      OR j.acknowledged_utc IS NULL
                  )
                ORDER BY j.created_utc DESC
            """, (
                owner_id,
                profile_id,
                owner_id,
            ))

            return [
                _notification_job(row) if summary_only else dict(row)
                for row in cursor.fetchall()
            ]


def get_guidance_job(job_id, owner_id, profile_id):
    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT j.*
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.id = %s
                  AND j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id IS NULL
                  AND p.owner_id = %s
            """, (
                job_id,
                owner_id,
                profile_id,
                owner_id,
            ))

            row = cursor.fetchone()

            return dict(row) if row else None


def acknowledge_guidance_job(job_id, owner_id, profile_id):
    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("""
                    UPDATE guidance_jobs j
                    SET acknowledged_utc = NOW()
                    FROM profiles p
                    WHERE j.id = %s
                      AND j.owner_id = %s
                      AND j.profile_id = %s
                  AND j.friend_id IS NULL
                      AND p.id = j.profile_id
                      AND p.owner_id = %s
                      AND j.status IN ('completed', 'failed')
                """, (
                    job_id,
                    owner_id,
                    profile_id,
                    owner_id,
                ))

                return cursor.rowcount == 1


def enqueue_friend_guidance_job(
    viewer_id,
    profile_id,
    friend_id,
    question,
):
    """Queue an authorized visitor Guidance request."""

    from friend_guidance_consent import load_guidance_accounts
    from account_blocks_db import lock_account_pair

    if not isinstance(question, str):
        raise ValueError("Invalid Guidance question.")

    question = question.strip()

    if not question or len(question) > 4000:
        raise ValueError("Invalid Guidance question.")

    job_id = uuid.uuid4().hex

    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:

                lock_account_pair(cursor, viewer_id, friend_id)
                accounts = load_guidance_accounts(
                    cursor,
                    viewer_id,
                    friend_id,
                )

                if (
                    accounts is None
                    or accounts["viewer_profile_id"] != profile_id
                ):
                    raise PermissionError(
                        "Friend Guidance is not authorized."
                    )

                cursor.execute("""
                    INSERT INTO guidance_jobs (
                        id,
                        owner_id,
                        profile_id,
                        friend_id,
                        question,
                        created_utc
                    )
                    VALUES (%s, %s, %s, %s, %s, clock_timestamp())
                    RETURNING id, status, created_utc
                """, (
                    job_id,
                    viewer_id,
                    profile_id,
                    friend_id,
                    question,
                ))

                return dict(cursor.fetchone())


def get_friend_guidance_job(
    job_id,
    viewer_id,
    profile_id,
    friend_id,
):
    """Retrieve one authorized visitor Guidance request."""

    from friend_guidance_consent import load_guidance_accounts

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL "
                "REPEATABLE READ READ ONLY"
            )

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if (
                accounts is None
                or accounts["viewer_profile_id"] != profile_id
            ):
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

            cursor.execute("""
                SELECT id,
                       question,
                       status,
                       answer,
                       error_message,
                       created_utc,
                       completed_utc
                FROM guidance_jobs
                WHERE id = %s
                  AND owner_id = %s
                  AND profile_id = %s
                  AND friend_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_blocks ab
                      WHERE ab.blocked_utc >= guidance_jobs.created_utc
                        AND ((ab.blocker_id = guidance_jobs.owner_id AND ab.blocked_id = guidance_jobs.friend_id)
                          OR (ab.blocker_id = guidance_jobs.friend_id AND ab.blocked_id = guidance_jobs.owner_id))
                  )
            """, (
                job_id,
                viewer_id,
                profile_id,
                friend_id,
            ))

            row = cursor.fetchone()

            return dict(row) if row else None


def list_friend_guidance_jobs(
    viewer_id,
    profile_id,
    friend_id,
    limit=20,
    before=None,
):
    """Retrieve a bounded page of visitor conversation history."""

    from friend_guidance_consent import load_guidance_accounts

    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid conversation page size.")

    if before is not None and (
        not isinstance(before, str)
        or not before
        or len(before) > 64
    ):
        raise ValueError("Invalid conversation cursor.")

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL "
                "REPEATABLE READ READ ONLY"
            )

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if (
                accounts is None
                or accounts["viewer_profile_id"] != profile_id
            ):
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

            cursor.execute("""
                SELECT j.id,
                       j.question,
                       j.status,
                       j.answer,
                       j.error_message,
                       j.created_utc,
                       j.completed_utc
                FROM guidance_jobs j
                WHERE j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_blocks ab
                      WHERE ab.blocked_utc >= j.created_utc
                        AND ((ab.blocker_id = j.owner_id AND ab.blocked_id = j.friend_id)
                          OR (ab.blocker_id = j.friend_id AND ab.blocked_id = j.owner_id))
                  )
                  AND (
                      %s::text IS NULL
                      OR (j.created_utc, j.id) < (
                          SELECT b.created_utc, b.id
                          FROM guidance_jobs b
                          WHERE b.id = %s
                            AND b.owner_id = j.owner_id
                            AND b.profile_id = j.profile_id
                            AND b.friend_id = j.friend_id
                            AND NOT EXISTS (
                                SELECT 1 FROM account_blocks ab
                                WHERE ab.blocked_utc >= b.created_utc
                                  AND ((ab.blocker_id = b.owner_id AND ab.blocked_id = b.friend_id)
                                    OR (ab.blocker_id = b.friend_id AND ab.blocked_id = b.owner_id))
                            )
                      )
                  )
                ORDER BY j.created_utc DESC, j.id DESC
                LIMIT %s
            """, (
                viewer_id,
                profile_id,
                friend_id,
                before,
                before,
                limit + 1,
            ))

            rows = [
                dict(row)
                for row in cursor.fetchall()
            ]

            has_more = len(rows) > limit
            jobs = rows[:limit]

            return {
                "jobs": jobs,
                "has_more": has_more,
                "next_cursor": (
                    jobs[-1]["id"]
                    if has_more else None
                ),
            }


def load_friend_conversation_context(
    job_id,
    viewer_id,
    profile_id,
    friend_id,
    limit=6,
):
    """Load recent completed exchanges before the current request."""

    from friend_guidance_consent import load_guidance_accounts

    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("Invalid conversation context limit.")

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL "
                "REPEATABLE READ READ ONLY"
            )

            accounts = load_guidance_accounts(
                cursor,
                viewer_id,
                friend_id,
            )

            if (
                accounts is None
                or accounts["viewer_profile_id"] != profile_id
            ):
                raise PermissionError(
                    "Friend Guidance is not authorized."
                )

            cursor.execute("""
                SELECT id, created_utc
                FROM guidance_jobs
                WHERE id = %s
                  AND owner_id = %s
                  AND profile_id = %s
                  AND friend_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_blocks ab
                      WHERE ab.blocked_utc >= guidance_jobs.created_utc
                        AND ((ab.blocker_id = guidance_jobs.owner_id AND ab.blocked_id = guidance_jobs.friend_id)
                          OR (ab.blocker_id = guidance_jobs.friend_id AND ab.blocked_id = guidance_jobs.owner_id))
                  )
                  AND status = 'running'
            """, (
                job_id,
                viewer_id,
                profile_id,
                friend_id,
            ))

            current = cursor.fetchone()

            if current is None:
                raise PermissionError(
                    "Current conversation request unavailable."
                )

            cursor.execute("""
                SELECT j.question, j.answer
                FROM guidance_jobs j
                WHERE j.owner_id = %s
                  AND j.profile_id = %s
                  AND j.friend_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_blocks ab
                      WHERE ab.blocked_utc >= j.created_utc
                        AND ((ab.blocker_id = j.owner_id AND ab.blocked_id = j.friend_id)
                          OR (ab.blocker_id = j.friend_id AND ab.blocked_id = j.owner_id))
                  )
                  AND j.status = 'completed'
                  AND j.answer IS NOT NULL
                  AND j.completed_utc <= %s
                  AND (j.created_utc, j.id) < (%s, %s)
                ORDER BY j.created_utc DESC, j.id DESC
                LIMIT %s
            """, (
                viewer_id,
                profile_id,
                friend_id,
                current["created_utc"],
                current["created_utc"],
                current["id"],
                limit,
            ))

            rows = cursor.fetchall()

    exchanges = []

    for row in reversed(rows):

        question = (row["question"] or "").strip()
        answer = (row["answer"] or "").strip()

        if not question or not answer:
            continue

        exchanges.append({
            "question": question[:1200],
            "answer": answer[:1800],
        })

    return exchanges


def cleanup_friend_guidance_history():
    """Bound temporary visitor conversation storage."""

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                WITH conversation_activity AS (
                    SELECT
                        owner_id,
                        profile_id,
                        friend_id,
                        MAX(
                            GREATEST(
                                created_utc,
                                COALESCE(
                                    completed_utc,
                                    created_utc
                                )
                            )
                        ) AS last_activity,
                        BOOL_OR(
                            status IN ('queued', 'running')
                        ) AS has_active_request
                    FROM guidance_jobs
                    WHERE friend_id IS NOT NULL
                    GROUP BY
                        owner_id,
                        profile_id,
                        friend_id
                ),
                ranked_responses AS (
                    SELECT
                        id,
                        ROW_NUMBER() OVER (
                            PARTITION BY
                                owner_id,
                                profile_id,
                                friend_id
                            ORDER BY
                                created_utc DESC,
                                id DESC
                        ) AS response_rank
                    FROM guidance_jobs
                    WHERE friend_id IS NOT NULL
                      AND status = 'completed'
                )
                DELETE FROM guidance_jobs j
                USING conversation_activity a
                WHERE j.owner_id = a.owner_id
                  AND j.profile_id = a.profile_id
                  AND j.friend_id = a.friend_id
                  AND j.friend_id IS NOT NULL
                  AND j.status IN ('completed', 'failed')
                  AND NOT a.has_active_request
                  AND (
                      a.last_activity
                          < NOW() - INTERVAL '24 hours'
                      OR (
                          j.status = 'failed'
                          AND COALESCE(
                              j.completed_utc,
                              j.created_utc
                          ) < NOW() - INTERVAL '24 hours'
                      )
                      OR EXISTS (
                          SELECT 1
                          FROM ranked_responses r
                          WHERE r.id = j.id
                            AND r.response_rank > 6
                      )
                  )
            """)

            deleted = cursor.rowcount

    return deleted
