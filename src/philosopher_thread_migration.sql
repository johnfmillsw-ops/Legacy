-- Mode now belongs to each turn; conversation.mode is the active composer.
-- Keep all original rows and their original turn modes unchanged.
DO $migration$
DECLARE old_fk text;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conrelid='public.journal_philosophy_conversations'::regclass
        AND conname='philosopher_conversation_identity'
    ) THEN
        ALTER TABLE public.journal_philosophy_conversations
            ADD CONSTRAINT philosopher_conversation_identity UNIQUE (entry_id, philosopher_id, language);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conrelid='public.journal_philosophy_turns'::regclass
        AND conname='philosopher_turn_conversation_identity'
    ) THEN
        SELECT conname INTO STRICT old_fk
        FROM pg_constraint
        WHERE conrelid='public.journal_philosophy_turns'::regclass
          AND confrelid='public.journal_philosophy_conversations'::regclass
          AND contype='f'
          AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (entry_id, philosopher_id, mode, language)%';
        ALTER TABLE public.journal_philosophy_turns ADD CONSTRAINT philosopher_turn_conversation_identity
            FOREIGN KEY (entry_id, philosopher_id, language)
            REFERENCES public.journal_philosophy_conversations(entry_id, philosopher_id, language)
            ON DELETE CASCADE;
        EXECUTE format('ALTER TABLE public.journal_philosophy_turns DROP CONSTRAINT %I', old_fk);
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid='public.journal_philosophy_turns'::regclass
          AND confrelid='public.journal_philosophy_conversations'::regclass
          AND contype='f'
          AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (entry_id, philosopher_id, mode, language)%'
    ) THEN
        RAISE EXCEPTION 'Unexpected old conversation constraint';
    END IF;
END
$migration$;
