-- User-owned reading shelves share the tweet service's transaction and database.
CREATE TABLE reading_shelf (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    parent_id uuid,
    title varchar(120) NOT NULL CHECK (length(btrim(title)) > 0),
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
    UNIQUE (id, owner_id),
    FOREIGN KEY (parent_id, owner_id) REFERENCES reading_shelf (id, owner_id),
    CHECK (id <> parent_id)
);
CREATE INDEX reading_shelf_owner_root ON reading_shelf (owner_id, id) WHERE parent_id IS NULL;
CREATE INDEX reading_shelf_children ON reading_shelf (parent_id, id);
CREATE TABLE shelf_entry (
    shelf_id uuid NOT NULL REFERENCES reading_shelf(id) ON DELETE CASCADE,
    tweet_id uuid NOT NULL REFERENCES tweets(id) ON DELETE CASCADE,
    slot integer NOT NULL CHECK (slot BETWEEN 0 AND 63),
    PRIMARY KEY (shelf_id, tweet_id),
    UNIQUE (shelf_id, slot)
);
CREATE INDEX shelf_entry_tweet ON shelf_entry(tweet_id);
