BEGIN;

SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '15s';

-- External content providers

CREATE TABLE discover_sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    source_url TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_sync_utc TIMESTAMPTZ,
    UNIQUE (provider, source_url)
);

-- Expandable interest categories

CREATE TABLE discover_topics (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (language, name)
);

-- Shared content library

CREATE TABLE discover_content (
    id TEXT PRIMARY KEY,

    source_id TEXT NOT NULL
        REFERENCES discover_sources(id)
        ON DELETE CASCADE,

    external_id TEXT NOT NULL,
    content_type TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    canonical_url TEXT NOT NULL UNIQUE,
    thumbnail_url TEXT,
    language TEXT NOT NULL DEFAULT 'und',

    published_utc TIMESTAMPTZ,
    collected_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_utc TIMESTAMPTZ,

    status TEXT NOT NULL DEFAULT 'pending',

    UNIQUE (source_id, external_id),

    CHECK (content_type IN ('article', 'video')),

    CHECK (status IN (
        'pending', 'active', 'blocked', 'expired'
    ))
);

-- Content classification

CREATE TABLE discover_content_topics (
    content_id TEXT NOT NULL
        REFERENCES discover_content(id)
        ON DELETE CASCADE,

    topic_id TEXT NOT NULL
        REFERENCES discover_topics(id)
        ON DELETE CASCADE,

    relevance REAL NOT NULL DEFAULT 1.0,

    PRIMARY KEY (content_id, topic_id),
    CHECK (relevance BETWEEN 0 AND 1)
);

-- Independent user settings

CREATE TABLE discover_settings (
    owner_id TEXT PRIMARY KEY
        REFERENCES users(id)
        ON DELETE CASCADE,

    personalization_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    interaction_tracking_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- User interest preferences

CREATE TABLE discover_preferences (
    owner_id TEXT NOT NULL
        REFERENCES users(id)
        ON DELETE CASCADE,

    topic_id TEXT NOT NULL
        REFERENCES discover_topics(id)
        ON DELETE CASCADE,

    weight REAL NOT NULL DEFAULT 0.5,
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (owner_id, topic_id),
    CHECK (weight BETWEEN 0 AND 1)
);

-- Optional behavioral history

CREATE TABLE discover_interactions (
    id TEXT PRIMARY KEY,

    owner_id TEXT NOT NULL
        REFERENCES users(id)
        ON DELETE CASCADE,

    content_id TEXT NOT NULL
        REFERENCES discover_content(id)
        ON DELETE CASCADE,

    interaction_type TEXT NOT NULL,
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (interaction_type IN (
        'open',
        'bookmark',
        'unbookmark',
        'dismiss',
        'like',
        'unlike'
    ))
);

-- Independent Discover feed categories

CREATE TABLE discover_categories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    display_order INTEGER NOT NULL DEFAULT 0
);

-- Bounded personalized recommendation cache

CREATE TABLE discover_feed_cache (
    owner_id TEXT NOT NULL
        REFERENCES users(id)
        ON DELETE CASCADE,

    category_id TEXT NOT NULL
        REFERENCES discover_categories(id)
        ON DELETE CASCADE,

    content_id TEXT NOT NULL
        REFERENCES discover_content(id)
        ON DELETE CASCADE,

    position INTEGER NOT NULL,
    generated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_utc TIMESTAMPTZ NOT NULL,

    PRIMARY KEY (owner_id, category_id, position),

    UNIQUE (owner_id, category_id, content_id),

    CHECK (position BETWEEN 1 AND 100),
    CHECK (expires_utc > generated_utc)
);

-- Indexed content retrieval

CREATE INDEX idx_discover_content_feed
ON discover_content (
    content_type,
    language,
    published_utc DESC NULLS LAST,
    id
)
WHERE status = 'active';

CREATE INDEX idx_discover_content_expiry
ON discover_content (expires_utc)
WHERE expires_utc IS NOT NULL;

CREATE INDEX idx_discover_content_topics_topic
ON discover_content_topics (
    topic_id,
    relevance DESC,
    content_id
);

CREATE INDEX idx_discover_preferences_owner
ON discover_preferences (
    owner_id,
    weight DESC
);

CREATE INDEX idx_discover_preferences_topic
ON discover_preferences (topic_id);

CREATE INDEX idx_discover_interactions_owner
ON discover_interactions (
    owner_id,
    created_utc DESC
);

CREATE INDEX idx_discover_interactions_content
ON discover_interactions (content_id);

CREATE INDEX idx_discover_interactions_expiry
ON discover_interactions (created_utc);

CREATE INDEX idx_discover_feed_expiry
ON discover_feed_cache (expires_utc);

CREATE INDEX idx_discover_feed_content
ON discover_feed_cache (content_id);

CREATE INDEX idx_discover_feed_category
ON discover_feed_cache (category_id);

COMMIT;
