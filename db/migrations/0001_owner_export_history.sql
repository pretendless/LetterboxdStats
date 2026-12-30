-- Export history for the owners in LETTERBOXD_OWNER_IDS. Database: letterboxd-film-catalog.
-- Additive: the catalog tables and the ownerless watch / rating / like / review /
-- import_batch tables are not touched. Safe to run again.
--
-- An export is an append-only list of changes against the owner's previous export.
-- The first one lists the whole library. The state after export N is the latest row
-- per (kind, item_key) over exports 1..N. Rows of an export with seq NULL are staged
-- and must be ignored.
--
-- WITHOUT ROWID keeps one written row per item: a rowid table would add a second one
-- for its primary-key index.

CREATE TABLE IF NOT EXISTS owner_export (
  owner_id     TEXT NOT NULL,
  export_id    TEXT NOT NULL,
  seq          INTEGER,
  account      TEXT NOT NULL,
  zip_sha256   TEXT NOT NULL,
  exported_at  TEXT NOT NULL,
  change_count INTEGER NOT NULL,
  started_at   TEXT NOT NULL,
  saved_at     TEXT,
  PRIMARY KEY (owner_id, export_id)
) WITHOUT ROWID;

CREATE UNIQUE INDEX IF NOT EXISTS idx_owner_export_seq ON owner_export (owner_id, seq);

CREATE TABLE IF NOT EXISTS owner_export_change (
  owner_id   TEXT NOT NULL,
  export_id  TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('film', 'diary', 'rating', 'like', 'review')),
  item_key   TEXT NOT NULL,
  removed    INTEGER NOT NULL DEFAULT 0,
  name       TEXT,
  year       INTEGER,
  logged_on  TEXT,
  watched_on TEXT,
  rating     REAL,
  rewatch    INTEGER,
  tags       TEXT,
  body       TEXT,
  PRIMARY KEY (owner_id, export_id, kind, item_key)
) WITHOUT ROWID;
