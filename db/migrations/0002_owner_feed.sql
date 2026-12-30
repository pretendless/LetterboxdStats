-- What the RSS feed showed between two full exports. Database: letterboxd-film-catalog.
-- Additive and safe to run again. The export tables of 0001 are not touched.
--
-- owner_feed is the poll state, one row per owner. A save replaces the version it read
-- and requires base_export_id to be the owner's latest export, so a parallel poll, a new
-- ZIP or /forget makes it fail instead of mixing two states.
-- checked_at is the start of the last successful check. Entries published before
-- gap_until may be missing. stopped is for polling (plan PR 5): a fixed word saying why it
-- stopped. It is here already because "migrate" runs every file each time, and SQLite
-- cannot repeat ALTER TABLE ADD COLUMN.
--
-- owner_feed_entry holds diary entries by their number in the feed. item_key is the same
-- entry in the export, NULL when it is not there. seen_at is NULL while the entry is in
-- the feed, meaning "at checked_at", so an unchanged feed rewrites no entries.

CREATE TABLE IF NOT EXISTS owner_feed (
  owner_id       TEXT NOT NULL PRIMARY KEY,
  version        TEXT NOT NULL,
  base_export_id TEXT NOT NULL,
  checked_at     TEXT,
  gap_until      TEXT,
  stopped        TEXT
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS owner_feed_entry (
  owner_id     TEXT NOT NULL,
  entry_id     TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('watch', 'review')),
  name         TEXT NOT NULL,
  year         INTEGER,
  watched_on   TEXT,
  rating       REAL,
  rewatch      INTEGER NOT NULL,
  liked        INTEGER NOT NULL,
  body         TEXT,
  tmdb_id      INTEGER,
  published_at TEXT NOT NULL,
  logged_on    TEXT NOT NULL,
  item_key     TEXT,
  seen_at      TEXT,
  misses       INTEGER NOT NULL,
  PRIMARY KEY (owner_id, entry_id)
) WITHOUT ROWID;
