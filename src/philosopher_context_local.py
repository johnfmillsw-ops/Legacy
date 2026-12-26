"""Read-only audit of the isolated philosopher-journal database. No provider calls."""
from psycopg.rows import dict_row

from philosopher_journals_local import guard, target_conn
from philosopher_learning_context import KEY, load_transcripts, context_for_chunk


def main():
    guard()
    with target_conn() as conn:
        conn.read_only = True
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SET LOCAL statement_timeout = '30s'")
            cur.execute("""
                SELECT d.id, d.profile_id, p.owner_id, e.id AS entry_id, d.metadata
                FROM journal_philosophy_guides g
                JOIN journal_entries e ON e.journal_id = g.journal_id
                JOIN journals j ON j.id = e.journal_id
                JOIN profiles p ON p.id = j.profile_id
                JOIN knowledge_documents d ON d.id = e.document_id
                                          AND d.profile_id = p.id
                WHERE d.metadata->>'origin' = 'written_journal'
                  AND d.metadata->>'journal_entry_id' = e.id
                ORDER BY d.id
            """)
            docs = cur.fetchall()
            old = [d for d in docs if not (d["metadata"] or {}).get(KEY)]
            current = [d for d in docs if (d["metadata"] or {}).get(KEY)]
            print("Isolated local philosopher learning audit")
            print("Previously indexed without dialogue context:", len(old))
            print("Indexed with contextual provenance:", len(current))
            for doc in current:
                transcript = load_transcripts(
                    cur, doc["profile_id"], doc["owner_id"], [doc["entry_id"]],
                )[doc["entry_id"]]
                cur.execute("""
                    SELECT chunk_index, chunk_text
                    FROM knowledge_chunks WHERE document_id = %s ORDER BY chunk_index
                """, (doc["id"],))
                chunks = cur.fetchall()
                if not chunks:
                    raise ValueError("Contextual document is missing its indexed chunks.")
                marker = doc["metadata"][KEY]
                if set(marker["chunks"]) != {str(c["chunk_index"]) for c in chunks}:
                    raise ValueError("Context marker does not cover the indexed chunks.")
                for chunk in chunks:
                    context_for_chunk(marker, transcript, chunk["chunk_index"], chunk["chunk_text"])
                print("PASS: Indexed philosopher document has sealed human-only evidence spans.")
            if old:
                print("Existing pilot entries need explicit reindexing to gain contextual evidence.")
                print("No reindexing was performed.")
            if not current:
                print("No contextual document yet. Test a new journal before production approval.")
    print("Read-only audit complete; no content printed, no credits used.")


if __name__ == "__main__":
    main()
