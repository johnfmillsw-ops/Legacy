BEGIN;

INSERT INTO discover_categories (
    id,
    name,
    enabled,
    display_order
)
VALUES
    ('articles', 'Articles', FALSE, 1),
    ('videos', 'Videos', FALSE, 2),
    ('science_technology', 'Science & Technology', FALSE, 3),
    ('culture_history', 'Culture & History', FALSE, 4)
ON CONFLICT (id) DO NOTHING;

COMMIT;
