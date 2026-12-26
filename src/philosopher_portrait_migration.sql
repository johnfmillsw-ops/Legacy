-- Only the isolated Philosopher Journals assets table receives a new column.
-- One shared original portrait per philosopher (the existing composite key).
ALTER TABLE philosopher_assets
    ADD COLUMN portrait_data BYTEA;
ALTER TABLE philosopher_assets
    ADD CONSTRAINT philosopher_portrait_bytes_valid CHECK (
        portrait_data IS NULL OR (
            kind='portrait' AND language='und' AND state='ready'
            AND byte_size IS NOT NULL AND byte_size BETWEEN 1 AND 10000000
            AND octet_length(portrait_data)=byte_size
        )
    );
