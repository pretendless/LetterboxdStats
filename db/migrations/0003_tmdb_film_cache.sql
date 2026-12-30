-- Films already fetched from TMDB, shared by every chart run. Database: letterboxd-film-catalog.
-- Additive and safe to run again. The earlier catalog tables (film, film_alias, film_genre,
-- film_country, film_company, film_person) are not read, changed or needed.
--
-- One row per film as an export names it, "Name|||Year". Film facts only: never add an
-- owner, a chat, a run or a time of day, because films saved together were watched by one person.
--
-- data is one JSON object, NULL when TMDB has no such film. One row instead of a row per
-- genre and person keeps a first run of 3,500 films at 3,500 written rows, and WITHOUT ROWID
-- saves a second one for the key. Do not add an index: each one adds a written row per film.
--
-- expires_on is the first day (UTC) the row may no longer be used. Expired rows are deleted,
-- because TMDB does not allow caching for longer than 6 months.

CREATE TABLE IF NOT EXISTS tmdb_film_cache (
  film_key   TEXT NOT NULL PRIMARY KEY,
  data       TEXT,
  expires_on TEXT NOT NULL
) WITHOUT ROWID;
