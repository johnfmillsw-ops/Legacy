-- Additive messaging schema. Run in a single transaction.
-- Deliberately separate from all knowledge and intelligence tables.
CREATE TABLE IF NOT EXISTS message_conversations (
    id TEXT PRIMARY KEY,
    user_low TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_high TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_message_utc TIMESTAMPTZ,
    last_seq BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT message_conversations_pair CHECK (user_low < user_high),
    CONSTRAINT message_conversations_unique_pair UNIQUE (user_low, user_high),
    CONSTRAINT message_conversations_seq CHECK (last_seq >= 0)
);

CREATE TABLE IF NOT EXISTS message_participants (
    conversation_id TEXT NOT NULL
        REFERENCES message_conversations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    last_read_seq BIGINT NOT NULL DEFAULT 0 CHECK (last_read_seq >= 0),
    PRIMARY KEY (conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_message_participants_user
    ON message_participants (user_id, conversation_id);

CREATE TABLE IF NOT EXISTS private_messages (
    conversation_id TEXT NOT NULL,
    seq BIGINT NOT NULL CHECK (seq > 0),
    sender_id TEXT NOT NULL,
    client_token TEXT NOT NULL,
    body TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4000),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (conversation_id, seq),
    FOREIGN KEY (conversation_id, sender_id)
        REFERENCES message_participants(conversation_id, user_id)
        ON DELETE CASCADE,
    UNIQUE (conversation_id, sender_id, client_token)
);
-- Supports unread lookup without scanning the full conversation.
CREATE INDEX IF NOT EXISTS idx_private_messages_sender_seq
    ON private_messages (conversation_id, sender_id, seq);
