"""Read-only original source resolution for shared journals."""

import hashlib

from memory_semantics import split_text
from shared_memory_sources import resolve_memory_source


class JournalSourceResolver:

    def __init__(self, cursor, owner_id, profile_id):
        self.cursor = cursor
        self.owner_id = owner_id
        self.profile_id = profile_id
        self.cache = {}

    def get(self, source_type, source_id):

        key = (source_type, source_id)

        if key not in self.cache:
            self.cache[key] = self._load(
                source_type, source_id
            )

        return self.cache[key]

    def _load(self, source_type, source_id):

        if source_type == "knowledge_chunk":

            self.cursor.execute("""
                SELECT
                    c.id,
                    c.document_id,
                    c.chunk_text AS content
                FROM knowledge_chunks c
                JOIN knowledge_documents d
                  ON d.id = c.document_id
                JOIN profiles p
                  ON p.id = d.profile_id
                WHERE c.id = %s
                  AND d.profile_id = %s
                  AND p.owner_id = %s
            """, (
                source_id,
                self.profile_id,
                self.owner_id,
            ))

            row = self.cursor.fetchone()

            if not row:
                return None

            parent = self.get(
                "knowledge_document",
                row["document_id"],
            )

            if not parent:
                return None

            return {
                **dict(row),
                "source_type": source_type,
                "source_id": source_id,
                "title": parent["title"],
                "event_date": parent.get("event_date"),
                "recorded_date": parent.get("recorded_date"),
            }

        if source_type == "archive_asset":

            self.cursor.execute("""
                SELECT
                    a.id,
                    a.title,
                    a.description,
                    a.location,
                    a.people,
                    a.event_date,
                    a.created_utc AS recorded_date
                FROM archive_assets a
                JOIN profiles p
                  ON p.id = a.profile_id
                WHERE a.id = %s
                  AND a.profile_id = %s
                  AND p.owner_id = %s
            """, (
                source_id,
                self.profile_id,
                self.owner_id,
            ))

            row = self.cursor.fetchone()

            if not row:
                return None

            content = "\\n".join(
                str(row[key])
                for key in (
                    "title",
                    "description",
                    "location",
                    "people",
                )
                if row[key]
            )

            return {
                **dict(row),
                "source_type": source_type,
                "source_id": source_id,
                "content": content,
            }

        return resolve_memory_source(
            self.cursor,
            self.owner_id,
            self.profile_id,
            source_type,
            source_id,
        )

    def validate_reference(self, reference):

        source = self.get(
            reference["source_type"],
            reference["source_id"],
        )

        if source is None:
            return None

        segments = split_text(
            source["content"], 8000
        )

        index = reference["segment_index"]

        if len(segments) != reference["segment_count"]:
            return None

        if not 0 <= index < len(segments):
            return None

        digest = hashlib.sha256(
            segments[index].encode("utf-8")
        ).hexdigest()

        if digest != reference["content_hash"]:
            return None

        return source

    def original(self, source):

        if not source:
            return None

        source_type = source["source_type"]

        if source_type == "knowledge_chunk":

            return self.original(
                self.get(
                    "knowledge_document",
                    source["document_id"],
                )
            )

        if source_type == "structured_memory":

            document_id = source.get(
                "source_document_id"
            )

            if not document_id:
                return source

            return self.original(
                self.get(
                    "knowledge_document",
                    document_id,
                )
            )

        if source_type == "knowledge_document":

            metadata = source.get("metadata") or {}

            if metadata.get("origin") == "written_journal":

                return self.get(
                    "journal_entry",
                    metadata.get("journal_entry_id"),
                )

            if (
                metadata.get("voice_journal_id")
                or metadata.get("ingestion_method")
                == "voice_journal"
            ):

                return self.get(
                    "voice_journal",
                    metadata.get("voice_journal_id"),
                )

        return source
