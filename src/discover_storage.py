"""Independent Discover content storage."""

import os
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()


@contextmanager
def discover_connection():
    from database import DATABASE_URL
    from recall_trial import configure_trial_connection
    with psycopg.connect(
        DATABASE_URL,
        connect_timeout=5,
        row_factory=dict_row,
    ) as connection:
        configure_trial_connection(connection)
        with connection.cursor() as cursor:
            cursor.execute(
                "SET LOCAL statement_timeout = '5s'"
            )
            cursor.execute(
                "SET LOCAL lock_timeout = '2s'"
            )
        yield connection


def store_content(cursor, item):
    """Store shared content metadata without user data."""

    if item["content_type"] not in ("article", "video"):
        raise ValueError("Unsupported content type.")

    cursor.execute(
        """
        INSERT INTO discover_content (
            id,
            source_id,
            external_id,
            content_type,
            title,
            description,
            canonical_url,
            thumbnail_url,
            language,
            published_utc,
            status
        )
        VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, 'pending'
        )
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (
            str(uuid4()),
            item["source_id"],
            item["external_id"],
            item["content_type"],
            item["title"],
            item.get("description", ""),
            item["canonical_url"],
            item.get("thumbnail_url"),
            item.get("language", "und"),
            item.get("published_utc"),
        ),
    )

    result = cursor.fetchone()

    return result["id"] if result else None
