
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


def list_guidance_jobs(owner_id, profile_id):
    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT j.*
                FROM guidance_jobs j
                JOIN profiles p ON p.id = j.profile_id
                WHERE j.owner_id = %s
                  AND j.profile_id = %s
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
                dict(row) for row in cursor.fetchall()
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
