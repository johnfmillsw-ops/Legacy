"""Consent boundary for external Friend Guidance processing.

Ordinary sharing and tagging do not depend on this module.
Missing or invalid consent always denies AI processing.
"""

from journal_privacy import (
    get_profile_consent,
    entry_is_eligible,
    load_entry_privacy,
)

from shared_memory_sources import resolve_memory_source
from llm import get_guidance_perspective


def remote_processing_allowed(profile):
    consent = get_profile_consent(profile)

    return (
        consent.get("has_consent") is True
        and consent.get("allow_remote_processing") is True
    )


def friend_guidance_allowed(profile):
    consent = get_profile_consent(profile)

    return (
        remote_processing_allowed(profile)
        and (consent.get("allow_friend_guidance") is True
        and type(consent.get("friend_guidance_version")) is int
        and consent.get("friend_guidance_version") == 2)
    )


def load_guidance_accounts(cursor, viewer_id, friend_id):

    if not viewer_id or not friend_id:
        return None

    if viewer_id == friend_id:
        return None

    cursor.execute("""
        SELECT
            viewer.id AS viewer_profile_id,
            viewer.profile_data AS viewer_data,
            owner.id AS owner_profile_id,
            owner.profile_data AS owner_data,
            owner.display_name AS author
        FROM profiles viewer
        JOIN profiles owner
          ON owner.owner_id = %s
        WHERE viewer.owner_id = %s
          AND EXISTS (
              SELECT 1
              FROM friendships f
              WHERE f.status = 'accepted'
                AND (
                    (
                        f.requester_id = viewer.owner_id
                        AND f.recipient_id = owner.owner_id
                    )
                    OR
                    (
                        f.recipient_id = viewer.owner_id
                        AND f.requester_id = owner.owner_id
                    )
                )
          )
        LIMIT 2
    """, (
        friend_id,
        viewer_id,
    ))

    rows = cursor.fetchall()

    if len(rows) != 1:
        return None

    row = rows[0]

    if not remote_processing_allowed({
        "profile_data": row["viewer_data"]
    }):
        return None

    if not friend_guidance_allowed({
        "profile_data": row["owner_data"]
    }):
        return None

    return {
        "viewer_profile_id": row["viewer_profile_id"],
        "owner_profile_id": row["owner_profile_id"],
        "author": row["author"],
        "guidance_perspective": get_guidance_perspective(
            row["owner_data"]
        ),
    }


def source_ai_allowed(
    cursor,
    owner_id,
    profile_id,
    source_type,
    source_id,
):
    """Check source-level restrictions and provenance.

    The caller must separately verify account consent
    and current sharing authorization.
    """

    source = resolve_memory_source(
        cursor,
        owner_id,
        profile_id,
        source_type,
        source_id,
    )

    if source is None:
        return False

    if source_type == "journal_entry":

        try:
            entry = load_entry_privacy(
                cursor,
                source_id,
                profile_id,
                owner_id,
            )
        except PermissionError:
            return False

        return (
            entry_is_eligible(entry)
            and entry["allow_ai_processing"] is True
        )

    if source_type == "knowledge_document":

        metadata = source.get("metadata") or {}

        if not isinstance(metadata, dict):
            return False

        if metadata.get("origin") == "written_journal":

            return source_ai_allowed(
                cursor,
                owner_id,
                profile_id,
                "journal_entry",
                metadata.get("journal_entry_id"),
            )

        if (
            metadata.get("voice_journal_id")
            or metadata.get("ingestion_method")
                == "voice_journal"
        ):

            return source_ai_allowed(
                cursor,
                owner_id,
                profile_id,
                "voice_journal",
                metadata.get("voice_journal_id"),
            )

        return True

    if source_type == "structured_memory":

        document_id = source.get("source_document_id")

        if not document_id:
            return False

        return source_ai_allowed(
            cursor,
            owner_id,
            profile_id,
            "knowledge_document",
            document_id,
        )

    return source_type in (
        "knowledge_entry",
        "voice_journal",
        "archive_asset",
    )
