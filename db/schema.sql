PRAGMA foreign_keys = ON;

DROP VIEW IF EXISTS v_game_catalog;
DROP TABLE IF EXISTS import_runs;
DROP TABLE IF EXISTS import_issues;
DROP TABLE IF EXISTS app_settings;
DROP TABLE IF EXISTS cart_items;
DROP TABLE IF EXISTS wishlist_covers;
DROP TABLE IF EXISTS wishlist_items;
DROP TABLE IF EXISTS purchases;
DROP TABLE IF EXISTS library_items;
DROP TABLE IF EXISTS title_aliases;
DROP TABLE IF EXISTS game_platforms;
DROP TABLE IF EXISTS game_covers;
DROP TABLE IF EXISTS games;
DROP TABLE IF EXISTS stores;
DROP TABLE IF EXISTS play_devices;
DROP TABLE IF EXISTS library_collections;
DROP TABLE IF EXISTS platforms;

CREATE TABLE platforms (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE library_collections (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE play_devices (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE stores (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE games (
    id                   INTEGER PRIMARY KEY,
    identity_key         TEXT NOT NULL UNIQUE,
    canonical_title      TEXT NOT NULL,
    sort_title           TEXT NOT NULL,
    status               TEXT CHECK (status IN ('unplayed', 'playing', 'to_play', 'completed', 'dropped') OR status IS NULL),
    status_source        TEXT,
    list_name            TEXT CHECK (list_name IN ('backlog', 'completed') OR list_name IS NULL),
    time_to_beat_minutes INTEGER,
    play_device_id       INTEGER REFERENCES play_devices(id),
    note                 TEXT,
    rating               INTEGER,
    created_at           TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at           TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE game_platforms (
    game_id     INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    platform_id INTEGER NOT NULL REFERENCES platforms(id),
    PRIMARY KEY (game_id, platform_id)
);

CREATE TABLE game_covers (
    game_id      INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    url          TEXT NOT NULL,
    thumb        TEXT,
    width        INTEGER,
    height       INTEGER,
    sgdb_game_id INTEGER,
    source       TEXT,
    steam_app_id INTEGER,
    igdb_game_id INTEGER,
    igdb_slug    TEXT,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE title_aliases (
    id           INTEGER PRIMARY KEY,
    game_id      INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    raw_title    TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    source       TEXT NOT NULL,
    occurrences  INTEGER NOT NULL DEFAULT 1,
    UNIQUE (game_id, raw_title, source)
);

CREATE TABLE library_items (
    id            INTEGER PRIMARY KEY,
    game_id       INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    collection_id INTEGER NOT NULL REFERENCES library_collections(id),
    raw_title     TEXT NOT NULL,
    source_row    INTEGER,
    UNIQUE (game_id, collection_id)
);

CREATE TABLE purchases (
    id                      INTEGER PRIMARY KEY,
    game_id                 INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    raw_title               TEXT NOT NULL,
    price                   REAL NOT NULL,
    store_id                INTEGER REFERENCES stores(id),
    store_raw               TEXT,
    purchased_on            TEXT,
    purchase_date_confidence TEXT NOT NULL DEFAULT 'unknown'
                             CHECK (purchase_date_confidence IN ('explicit', 'inferred', 'unknown')),
    source_row              INTEGER NOT NULL
);

CREATE TABLE wishlist_items (
    id             INTEGER PRIMARY KEY,
    game_id        INTEGER REFERENCES games(id) ON DELETE SET NULL,
    raw_title      TEXT NOT NULL,
    platform_label TEXT NOT NULL,
    source_row     INTEGER NOT NULL,
    steam_app_id   INTEGER,
    UNIQUE (raw_title, platform_label)
);

CREATE TABLE wishlist_covers (
    wishlist_id INTEGER PRIMARY KEY REFERENCES wishlist_items(id) ON DELETE CASCADE,
    url         TEXT NOT NULL,
    width       INTEGER,
    height      INTEGER,
    fetched_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE wishlist_prices (
    steam_app_id       INTEGER PRIMARY KEY,
    title              TEXT,
    url                TEXT,
    current_retail     REAL,
    current_keyshops   REAL,
    historical_retail  REAL,
    historical_keyshops REAL,
    steam_price        REAL,
    steam_currency     TEXT,
    currency           TEXT,
    fetched_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE cart_items (
    id             INTEGER PRIMARY KEY,
    title          TEXT NOT NULL,
    price          REAL,
    platform_label TEXT,
    source         TEXT
);

CREATE TABLE import_issues (
    id          INTEGER PRIMARY KEY,
    severity    TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    code        TEXT NOT NULL,
    source_file TEXT,
    source_row  INTEGER,
    detail      TEXT NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE import_runs (
    id            INTEGER PRIMARY KEY,
    imported_at   TEXT NOT NULL DEFAULT (datetime('now')),
    source_dir    TEXT NOT NULL,
    database_path TEXT NOT NULL,
    games         INTEGER NOT NULL,
    library_items INTEGER NOT NULL,
    purchases     INTEGER NOT NULL,
    wishlist_items INTEGER NOT NULL,
    cart_items    INTEGER NOT NULL,
    issues        INTEGER NOT NULL,
    total_spent   REAL NOT NULL
);

CREATE INDEX idx_games_status ON games(status);
CREATE INDEX idx_games_list_name ON games(list_name);
CREATE INDEX idx_games_sort_title ON games(sort_title);
CREATE INDEX idx_games_canonical_title ON games(canonical_title);
CREATE INDEX idx_title_aliases_identity_key ON title_aliases(identity_key);
CREATE INDEX idx_title_aliases_raw_title ON title_aliases(raw_title);
CREATE INDEX idx_library_items_game_id ON library_items(game_id);
CREATE INDEX idx_library_items_collection_id ON library_items(collection_id);
CREATE INDEX idx_purchases_game_id ON purchases(game_id);
CREATE INDEX idx_purchases_purchased_on ON purchases(purchased_on);
CREATE INDEX idx_purchases_store_id ON purchases(store_id);
CREATE INDEX idx_wishlist_items_game_id ON wishlist_items(game_id);
CREATE UNIQUE INDEX idx_wishlist_items_steam_app ON wishlist_items(steam_app_id) WHERE steam_app_id IS NOT NULL;

CREATE VIEW v_game_catalog AS
SELECT
    g.id,
    g.canonical_title,
    g.sort_title,
    g.status,
    g.list_name,
    g.time_to_beat_minutes,
    pd.name AS play_device,
    (
        SELECT group_concat(p.name, ', ')
        FROM game_platforms gp
        JOIN platforms p ON p.id = gp.platform_id
        WHERE gp.game_id = g.id
    ) AS platforms,
    (
        SELECT group_concat(lc.name, ', ')
        FROM library_items li
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE li.game_id = g.id
    ) AS collections,
    (
        SELECT COUNT(*)
        FROM purchases pu
        WHERE pu.game_id = g.id
    ) AS purchase_count,
    (
        SELECT ROUND(COALESCE(SUM(pu.price), 0), 2)
        FROM purchases pu
        WHERE pu.game_id = g.id
    ) AS total_spent
FROM games g
LEFT JOIN play_devices pd ON pd.id = g.play_device_id;
