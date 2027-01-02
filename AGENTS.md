# Agent notes

This file is for Cursor agents working in this repository. It is not user-facing. User-facing copy and `README.md` stay English and do not mention Telegram2Telemost. This file names the shared route and secrets so an agent does not break them. Names and locations only — never secret values.

## @lebxdbot

- Bot: `@lebxdbot`
- Commands: `/start` and `/stop` for everyone. `/charts` and `/forget` (see **Owner export history (D1)**), `/test` (see **Owner export history (D1)**) and `/logout` (see **Removed sign-in window**) only for owners; they stay out of the public menu and get no reply from other chats
- Webhook: `POST https://t2t-box.prtndz.workers.dev/lebxd`
- Workflow **Set webhook** registers that URL
- Workflow **Setup bot** writes the English description (empty-chat card), short description (profile), and `/start` `/stop` menu. It does not set the webhook, the display name, or the Start button. The Start button is Telegram's own control on an empty chat; a tap sends `/start`.
- Description copy lives in `worker/bot_profile.mjs`. `DESCRIPTION` (≤ 512) is the empty-chat / “What can this bot do?” card and ends with an `Author:` block of full https links (not labeled contact). Feature copy only — do not list default values (no “Default is …”, no “default 20/4/10”). Keep the Author block unchanged when refreshing. `ABOUT` (≤ 120) is the short profile / share line: product sentence plus `Contact: @prtdz` only. After merge, the user must run **Setup bot** for Telegram to pick up the text.

## Cloudflare worker

- Worker name: `t2t-box` (display name T2T-Box)
- Account worker URL: `https://t2t-box.prtndz.workers.dev`
- This one worker also serves `POST /tg2tm` for `@tg2tmbot`
- Do not remove the `/tg2tm` route
- Do not rename the worker
- Do not point `@tg2tmbot` at this worker until a separate cutover

## KV

- Binding: `BOT_KV`
- Namespace id must stay `69c9d9f3572a48469a312e5914e8a233` (the live tg2tm data)
- Letterboxd keys use the `lebxd:` prefix
- Do not switch back to the empty namespace `t2t-box-BOT_KV` (`77ae9d1d59764c3fb82ff615296e0a1e`)

## Owner export history (D1)

- Module: `scripts/letterboxd_history.py` (ZIP, D1, comparison, copy), run by `scripts/letterboxd_history.mjs`. `letterboxd.yml` runs it in its own steps before the chart step: `is-owner`, then `previous` and `compare` for owners only. Mini App ZIP and STATS of a non-owner run `remember`, which saves that Telegram id's library from the uploaded ZIP. All of these have `continue-on-error`, so they cannot stop the charts.
- `previous` writes the library this run animates from, before this run reads the feed or saves a ZIP. Keep it above every step that writes to D1. A ZIP upload writes the last full export, without stored RSS rows: the charts and the comparison use only that ZIP and the new one. `/charts` writes the library as the owner's last `/charts` or full ZIP left it, including stored RSS. `/test` writes the last full export. The chart step gets the path in `PREVIOUS_LIBRARY_ZIP` and animates from it. `info.json` in the same folder has `as_of`, the UTC time or day of that library: a file, because a step's env is printed in the public log. The variable is empty when there is nothing to compare with: no saved library, not an owner, a failure, or a ZIP that `compare` did not report as `compared` (the first, someone else's, a repeated one, or a chat ZIP that is older). A Mini App ZIP that is older than the saved export is compared and saved, and the charts animate from the previous full export. The step sends no messages and has no bot token.
- `letterboxd.yml` with `source=library` runs `rebuild` instead of `compare`: it writes the saved library as a ZIP in the runner's temp folder, and the chart step reads it from `LIBRARY_ZIP`. Mini App STATS uses that source for every user who uploaded a ZIP. The chart scripts do not know the difference. The ZIP has no `profile.csv`, so it can never be compared or saved. Never upload it as an artifact. If a Mini App STATS rebuild finds nothing saved, it charts that user's ZIP and the app says the feed was not read.
- `/charts` starts that run after the usual wizard questions (`handleChartsCommand`, wizard state `source: "library"`). It is not in the menu, and non-owners get no reply. The Worker cannot see D1, so the job tells an owner with no saved library to send a full ZIP. A ZIP sent during the questions switches to the ZIP flow.
- `/test` is the same wizard and the same chart and animation path (`handleTestCommand`, `source: "test"`). Animations compare the rebuilt library (saved ZIP plus RSS) with the last full export, not with the library the last `/charts` left. The feed is read for that run and is not stored, so the next `/charts` still uses the previous library of the last chart run. Same owner gate as `/charts`. Not in the menu. The message before the charts is owner-only: `/test` says `Added since the export: N` (N since the ZIP); `/charts` says `Added since the check: N` (N since the previous check).
- **NoRSS** is an owner-only chart setting, default off. The gate is `LETTERBOXD_OWNER_IDS` in a private chat, the same check as `/test`. `LOGIN_CHAT_IDS` does not show it. Mini App Settings and the bot Customize wizard offer it only to those owners. When it is on, Mini App STATS and an owner's `/charts` run use `source: "test"`. A ZIP run stays a ZIP run. The copyable summary may include `NoRSS: yes.` or omit the line; paste accepts both, and a missing line means off. A non-owner paste or Mini App save cannot turn it on.
- `rebuild` sends one message before the charts: `freshness_message` in `letterboxd_history.py`. More facts about the data, such as a feed check, go into its `facts` and `note` arguments. If only this message fails to send, the charts still run.
- Diary and review rows of that ZIP follow Letterboxd's own order (`_row_order`). It decides ties such as two ratings of one film on one day.
- The chart step's log is public too. `publicStderr` in `letterboxd_genres_run.mjs` passes on code locations and error types only; the full error goes to the chat. Never print a title in the chart scripts.
- Owners: secret `LETTERBOXD_OWNER_IDS`, comma-separated Telegram ids, empty means nobody. Set it in Actions **and** on worker `t2t-box`. Never commit the ids and never use an Actions *variable*: variables are printed in the public log.
- Database `letterboxd-film-catalog`, id `af478048-65b8-4778-99dd-956a21da532c`. Tables `owner_export` and `owner_export_change`, from `db/migrations/`. The taste tables `watch`, `rating`, `like`, `review`, `import_batch` have no owner column: never write owner data there.
- The Worker has no D1 binding. The jobs use the HTTP API with `CLOUDFLARE_API_TOKEN` (needs Account, D1, Edit).
- `CLOUDFLARE_API_TOKEN` can also deploy the worker, and the chart step reads ZIPs from any user. Keep it out of that step, of job-level `env`, and of every process except `letterboxd_history`, `letterboxd_film_cache` and the `targets` and `save` steps of `letterboxd_rss_poll`. A separate step is needed: a child process can read its parent's environment through `/proc`.
- Every statement filters by `owner_id`. Rows with `owner_export.seq` NULL are staged: ignore them.
- One written row per item. A secondary index on `owner_export_change` would double the write cost (Free plan: 100,000 rows written per day).
- An owner's history is bound to the username in `profile.csv`, because owners also receive other people's ZIPs as forwards. Do not drop that check. A Mini App library is bound to the Telegram id of the signed-in user and to the username in that user's own ZIP. Two Telegram ids never share a library. The owner uniqueness check looks only at other owner ids, so a Mini App copy of a public export does not block an owner.
- Logs are public: fixed words only, no ids, titles, ratings, review text, or database error text.
- RSS layer: `scripts/letterboxd_rss.py` (parsing, matching, no I/O), `scripts/letterboxd_rss_store.py` (D1) and `scripts/letterboxd_rss_poll.py` (the steps of a check, and all RSS chat copy). Tables `owner_feed` and `owner_feed_entry`, from `0002_owner_feed.sql`. Without them `/charts` uses the last ZIP and a check ends quietly. A save is one `D1.batch`, guarded by the owner's latest export and by `owner_feed.version`: keep both guards in every write, or `/forget` and a new ZIP can be undone by a running check.
- **Library history** → `migrate` runs every file in `db/migrations/` each time, so each statement must be safe to repeat (no `ALTER TABLE ADD COLUMN`). Run it after a merge that adds a file.
- `/forget` deletes the RSS tables too, and works before `0002` has run.
- `/forget`, then `/forget yes`, starts **Library history** (`library-history.yml`) with `forget`. Non-owners get no reply, and the command is not in the menu.

## Film cache (TMDB)

- `scripts/letterboxd_film_cache.py`, table `tmdb_film_cache` from `0003_tmdb_film_cache.sql`. `letterboxd.yml` runs `load` right before the chart step and `save` right after it, for everyone. Both have `continue-on-error`. Without the table or D1, the charts ask TMDB for every film.
- The table is shared by all users: film metadata only. Never add an owner, a user, a count of requests or a time of day.
- TMDB terms, 1.C: nothing from TMDB may be cached for more than 6 months. `FILM_DAYS` is 170, because D1 can restore deleted rows for 7 more days. Never raise it above 173. `load` skips expired films and `save` deletes them. Nothing runs on a schedule, so without chart runs they stay in the table, unused.
- `None` means TMDB has no such film, and is stored for `RETRY_DAYS`. A failed request or a partial answer is never stored.
- `load` reads the whole table, so no step with the Cloudflare token opens a user's ZIP. The steps share `$RUNNER_TEMP/letterboxd-films/`. `new.jsonl` comes from the step that reads ZIPs: `save` checks every line and keeps known fields only.
- A new field from TMDB: add it to `extract_deep_fields` and `stored_form`. Stored films without it then count as incomplete and are fetched again.
- One written row per film, so no secondary index and no `last_used` column.
- The old tables `film` and `film_*` in the live database are not used.

## RSS checks

- The feed is read only when an owner sends `/charts` or `/test`, or when a Mini App user taps STATS: three steps of `letterboxd.yml` before `rebuild`. A ZIP upload does not read the feed. The owner decided there is no schedule, so do not add one. Keep `crons = []` in `worker/wrangler.toml`: a deploy without the key leaves the old trigger on the worker.
- `targets` reads the username from D1 for that Telegram id, `fetch` makes the request and parses the XML, `save` writes to D1. The login is the username in that account's saved export. `fetch` gets no secret in its environment. All three have `continue-on-error`: whatever happens, the charts use what is saved. `/test` skips `save`: `rebuild` applies that fetch in memory. If the ZIP has no username, or the feed cannot be read, Mini App STATS keeps the ZIP charts and the app says so.
- One request with the User-Agent `LetterboxdStats/1.0 (+repository URL)`. No retry. At most one redirect, only to https on `letterboxd.com`, and then the feed's own links must name the expected username. Never add a proxy, a browser User-Agent or anything else that gets around a refusal.
- A refusal (any 4xx except 404, 408, 410 and 429, or a Cloudflare challenge with any status) or a missing feed (404, 410) sets `owner_feed.stopped`. Only a new full export starts the checks again: `stopped` counts only while `base_export_id` is the latest export. There is no command or manual reset.
- HTTP 429 never stops the checks: runners share addresses, and each request is one `/charts` of the owner. A `Retry-After` is saved in `owner_feed.stopped` as `limited <retry_at>`, and no `/charts` of that owner asks before that time, not even after a new export.
- Everything else (another redirect, 408, 5xx, timeout, broken or empty feed) stores nothing, and the next `/charts` asks again.
- The message before the charts is the only one about RSS. It gives the last successful check and says when this run could not read the feed, when the feed is off, and when entries may be missing. `save` leaves the file `letterboxd-feed/read` in `RUNNER_TEMP` when it worked; without it the message says the feed could not be read. Keep that default.
- A cached copy counts as made `Age` seconds ago, and one older than the last check is ignored. An entry that only the feed had is deleted by the first check without it, if the feed still reaches further back. `owner_feed_entry.misses` is not used.
- In the chart ZIP an entry that only the feed has gets the key `rss:<number>` and sorts after export entries of the same day.

## Worker secrets

On worker `t2t-box`:

- `LEBXDBOT_TOKEN`
- `TG2TM_TOKEN`
- `GHLEBXD_DISPATCH_TOKEN` — LetterboxdStats Actions read/write only
- `GHTG2TM_DISPATCH_TOKEN`
- `WEBHOOK_SECRET` — shared by both webhook paths
- `UPLOADER_SECRET`
- `LETTERBOXD_OWNER_IDS` — comma-separated numeric Telegram ids of the owners. Enables `/charts`, `/test`, `/forget` and `/logout`. Empty or missing means nobody. A secret, not a var: this repository is public and a deploy drops vars that are not in `wrangler.toml`. Never commit a real owner id

Var `LOGIN_CHAT_IDS` = `8502935020,5513343655`.

## GitHub Actions

Repository: `pretendless/LetterboxdStats`.

Secrets:

- `LEBXDBOT_TOKEN`
- `WEBHOOK_SECRET`
- `TMDB_BEARER_TOKEN`
- `CLOUDFLARE_API_TOKEN` — deploys the worker and reads/writes D1
- `CLOUDFLARE_ACCOUNT_ID`
- `LETTERBOXD_OWNER_IDS` — same value as on the worker. Used by the owner steps of `letterboxd.yml`

Chart workflow: `letterboxd.yml`. **Deploy worker** publishes `t2t-box`.

`letterboxd.yml` masks `chat_id` and `file_id` before any step prints them. Keep that step first.

## Removed sign-in window

`/login` and `/export` signed in to Letterboxd in a remote browser on a runner. They were removed because Letterboxd puts a human check in front of both pages. Do not bring them back, and add nothing that hides automation or gets around a check.

- Code left: `worker/src/letterboxd_account.js`. An owner who sends `/login` or `/export` gets one reply that points to `/charts` and the ZIP. Others get none.
- `/logout` deletes the KV key `lebxd:account:session:<chat id>`: an encrypted session from an old `/login`. Nothing reads or writes that key now. KV drops it 90 days after its save, so `/logout` can go once no key with that prefix is left. It needs no secret of its own.
- Never accept a password in chat. Text after these commands is deleted, not read.
- Durable Object class `SignInWindow`: `worker/wrangler.toml` holds a `deleted` entry under `[exports]`. A deploy without it fails while the class still exists on Cloudflare. Remove it only after a deploy has printed "Safe to remove from `exports`: SignInWindow". A version from before the deletion cannot be restored with a Cloudflare rollback: deploy again from git instead.

## Dispatch tokens

The live tg2tmbot worker must keep `GH_DISPATCH_TOKEN` until its webhook moves. Do not copy that token onto `t2t-box` under the old name.

## Dates

Month before year. `2021-06.2022` means 2021-01-01 through 2022-06-30.

## Copy

Leave the vendored `tg2tm/` wizard as it is until a separate cutover. Do not remove `POST /tg2tm`. Do not put the shared route, `@tg2tmbot`, or Telegram2Telemost into `README.md` or new user-facing chat copy.

## Chart palette

One palette, `palette_color` in `scripts/letterboxd_palette.py`. It is a smooth piecewise-linear interpolation in OKLab `(L, a, b)` through five knots:

- 0 deep purple `#5922BF` = RGB (89, 34, 191)
- 0.15 blue `#3FB7EB` = RGB (63, 183, 235)
- 0.35 green `#03E53E` = RGB (3, 229, 62)
- 0.8 orange `#FC7A02` = RGB (252, 122, 2)
- 1 deep burgundy `#890E3A` = RGB (137, 14, 58)

The three middle knots are the measured logo circles (median sRGB of each non-overlapping interior: 12px erosion, then a center disk). Their positions are `LOGO_BLUE_T`, `LOGO_GREEN_T`, `LOGO_ORANGE_T`; the uneven spacing is deliberate so the scale is not homogeneous. The ends are `END_PURPLE_RGB` and `END_BURGUNDY_RGB`: darker than the logo colors (OKLab L 0.44 and 0.41) but still at least 2.2:1 on black. A knot returns those bytes exactly. Each segment is the straight OKLab line between its knots, so lightness does not jump.

Never use hue bands, hard cuts, holds, or easing.

A rating maps with `t = 1 − (rating − 0.5) / 4.5` (`RATING_VMIN = 0.5`, `RATING_VMAX = 5.0`), clamped to 0–1. So 5 is deep purple, 0.5 is deep burgundy, 4.325 is logo blue, 3.425 is green, and 1.4 is logo orange. This reversal is only the rating map. Discrete series below still start at the purple side.

Discrete ordered series (watch years, ranked genres), earliest or lowest first, use `categorical_positions`. This is the permanent rule:

- N = 1 → `[0.35]`, exact logo green
- N = 2 → `[0.15, 0.8]`, exact logo blue and orange
- N = 3 → `[0.15, 0.35, 0.8]`, the three logo colors
- N ≥ 4 → even bin midpoints `t_i = (i + 0.5) / N` for `i = 0 .. N−1`

Four or more values sample the full 0–1 palette. There is no quadratic bend and no snap onto the logo knots. N = 4 is `[0.125, 0.375, 0.625, 0.875]`. N = 7 is `[0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5] / 7`.

Genre-name colors (decade×genre / genre×year stacks and any other chart that colors by genre label): one run-wide map from `genre_spectrum_color_map` over the stable union of filtered genre names (`stable_genre_names`, casefold). Assign reversed `categorical_colors` so the spectrum reads burgundy/red → purple/violet. Same genre name → same hex everywhere in the run; a chart’s top-N subset keeps those global colors (unused slots omit). Stack bottom→top and legend rows follow `genres_in_spectrum_order` among genres present. Do not rebuild the map from each chart’s top-N alone. Horizontal **watches by genre** bars stay watch-year colored (`watch_year_palette`), not genre-name colored.

Country colors in stacks: `country_color_map`, red → violet like genres. The 24 countries in `_COMMON_COUNTRIES` always keep their color. Any other country gets a place from its name (crc32) and moves on when that place is taken. Do not build it in alphabetical order: the United Kingdom and the United States would look the same. It holds 24 countries in one chart.

Pieces that belong to no group: `OTHER_HEX` `#99AABB` for the rest of a top 10, `NO_DATA_HEX` `#445566` for views without data. In the pace columns the mean line is white (`FG`), because orange is one of the piece colors.

In-plot inset panels (**Most reviewed years**, genre swatch legends, **Top review**): fill with the same logo-background charcoal gradient as **No date** (`undated_charcoal_colormap` / `#2C3440` → `#14181C`, logo-native top→bottom) via `paint_inset_panel_logo_background` — opaque charcoal underlay + clipped gradient on the **same** rounded `FancyBbox` as the border (no black halo between stroke and fill). Seat with ~12 px margin from the axes edge (`INSET_PANEL_EDGE_PAD_PX`), not flush to corners. Default type ~8.5 / title 10 (`INSET_PANEL_FONTSIZE` / `INSET_PANEL_TITLE_FONTSIZE`) so panels read larger without crushing the chart. Most reviewed years / genre legends: top-left, panel bottom at the tallest-bar shelf, raise only to clear bars/tips (slight ylim / figure pad only as needed). Keep 5 rows per column with last-two rebalance (`inset_panel_column_sizes`). Multi-column mark lines size columns from measured text width, reserving at least 5 count digits so large ≡ / ♥ totals do not overlap the next column.

Engagement marks **everywhere** (inside bars/columns, tips, side/in-plot lists, titles, overflow labels, search if chart-side): ♥ = brand orange `#ff8000` (`MARK_LIKE_HEX`), ≡ = brand blue `#40bcf4` (`MARK_REVIEW_HEX`); keep bold ≡ where already bold. Never leave ♥/≡ white for contrast inside bars — rank/name/count digits may stay `ON_BAR` / tip colors, but split the text artist so marks get logo colors. Top review ★/½ string (including U+00BD `½`) is brand green `#00e054` (`MARK_STAR_HEX`) on its own line under the title. These brand hexes are distinct from the measured `LOGO_*_HEX` palette knots.

Watch-year stacks: dated years alone feed `categorical_positions` via `watch_year_palette`. `UNDATED_WATCH_YEAR` / **No date** is the logo-background charcoal gradient (`UNDATED_LOGO_TOP_HEX` `#2C3440` → `UNDATED_LOGO_BOTTOM_HEX` `#14181C`) — not a colormap slot and not solid white. Fill orientation follows the bar: **vertical** columns keep the logo axis (top→bottom); **horizontal** bars rotate 90° (left→right). Legend swatches always use the logo-native **vertical** gradient with `UNDATED_LEGEND_EDGE` on black.

## Names of chart parts

- Every artist that can move between two pictures of a chart has a name from `tag` in `scripts/letterboxd_capture.py`: a part and a key such as a year, a genre or `Name|||Year`. Give one to every new bar, point, label and panel row. The key must not depend on the other rows or on a shortened label. `test_letterboxd_capture.py` fails when a name is missing or used twice.
- `save_dark_figure` calls the hook of `capturing` after the picture is written. Every chart must be saved through it. Naming and capturing must not change a byte of the PNG.
- `scripts/letterboxd_animation.py` turns two captured pictures of a chart into an MP4. It knows parts, not charts: do not add code for one chart, name the parts instead. `test_every_chart_is_redrawn_whole` fails when a chart draws something that it cannot redraw.
- A line chart, or a chart of vertical `segment` columns whose keys are months, weeks or days, slides when steps left at its start and came at its end. The window is read from the two pictures: never put a number of months there. Two charts with different steps (days, weeks, months) are not compared and give no animation. The step comes from the keys, which must be `YYYY-MM` or `YYYY-MM-DD`, in order, with no gaps.
- A group that joins or leaves a top 10 changes pieces of old columns. The animation treats them as changed, although their totals stay. `Change.changed`, and so the caption, counts only the columns over time whose total changed.
- A chart with the same rows, points and lists gives no animation, even when its colors differ.
- A `Picture` holds film titles and review text. Never print it or put it in an artifact. The run deletes its temp copies. A Mini App run may keep the last pictures in KV with the published chart files, and only for as long as those files: the next Mini App animation reuses them instead of drawing the earlier library again.
- Rows with equal values need an order of their own, such as by name. The row order of an export is not one: it changes between exports.

## Animations for owners

- `scripts/letterboxd_animations.mjs` decides and measures the time, `scripts/letterboxd_animate.py` does the work, `letterboxd_genres_run.mjs` sends. A run has them only when `PREVIOUS_LIBRARY_ZIP` is set, so nobody but an owner does. For everyone else the requests to Telegram must stay exactly as they are, retries included: `test_letterboxd_animations.py` compares them.
- An animation takes the place of its picture. A chart that changed is sent only as that animation. A chart with no changes is sent as the still picture. Albums of up to 10 stay for groups of pictures, and a refused album falls back to one picture at a time. Every animation failure ends in the plain picture at its place, with one fixed line in the log.
- Nothing here knows how many charts there are. A new chart is animated and falls back to its picture once its parts are named and its file is in `CALENDAR_PNGS` or `GENRE_PNGS`.
- Pictures only: `LETTERBOXD_ANIMATIONS: "off"` in `letterboxd.yml`, no ffmpeg, no `info.json`, the same library twice, or a sent ZIP that was exported before `as_of`. A ZIP run's `as_of` is the previous export, so this skip is for a ZIP older than that baseline.
- All animations of a run share 240 seconds. What is not ready by then is a picture. Drawing the earlier charts has its own limit, 180 seconds for each script.
- The earlier charts are drawn with the settings of this run, after the later ones, from the same TMDB answers and without a request. They get no bot token, or the genre script would write its progress twice. A Mini App run reuses the last published pictures when they are of that earlier library and the same settings: `restore` in `letterboxd_app_store.mjs` fetches them, the chart step never sees the Cloudflare token. Chat runs still redraw. `/test` reuses only when those pictures are of the last full export.
- Only a run with animations waits after HTTP 429, as long as `retry_after` says (up to 300 seconds) and once per message.
- `scripts/install_ffmpeg.sh` installs ffmpeg on the runner: the images of ubuntu-24.04 and ubuntu-26.04 do not have it. The step is skipped when there is nothing to animate.

## Rewatch averages toggle

Wizard / Actions / `ChartOptions.include_rewatch_in_averages` (env `LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES`). Default **false**: `merged_film_ratings` (one Name+Year). **true**: each rated diary row contributes via `ratings_for_averages` / `diary_rated_views_plus_gaps`. Threshold gates and `(n)` unique-film counts stay on unique rated films. Most often in the diary and search-keyword lists ignore this flag. Do not edit the vendored `tg2tm/` wizard for this.

## Likes / reviews display toggles

Wizard / Actions / `ChartOptions.show_likes` / `show_reviews` (env `LETTERBOXD_SHOW_LIKES` / `LETTERBOXD_SHOW_REVIEWS`). Both default **true**. When false, that mark is omitted everywhere (tips, titles, Most liked / Most reviewed, search lines, inside-bar labels) by clearing liked / reviewed keys before chart and search builders. Reviews off also skips the Top review wizard step and forces `show_top_review=false`. Settings summary: `Likes: yes/no.`; when Top review is off, `Reviews: yes/no.` (no Top review line). Paste accepts them (missing → yes).

## Top review panel

Wizard / Actions / `ChartOptions.show_top_review` (env `LETTERBOXD_SHOW_TOP_REVIEW`). Default **true**. Only offered when Reviews is on. Customize can turn it off. When true, listed ranking charts get an in-plot panel: film title (year), optional ♥ when that film is in likes/films.csv, optional pick-rating stars on their **own line below the title** (`★` × floor + `½` when fractional; omit the star line when unrated), review text truncated to `TOP_REVIEW_MAX_CHARS` (280) with ellipsis, and review Date. Corner: **bottom-right** on watches/count / Most often / higher-rating (panel bottom aligns with the last bar bottom); **top-right** on lower-rating (panel top aligns with the first bar top; raise on bar/tip overlap like other top insets). Keep side edge margin from plot edges. Walk drawn ranks (1, 2, …) to the first row with a qualifying review; omit only if none in the top have one. Among that row’s reviews: watches/count / Most often and higher-rating charts → highest `reviews.csv` Rating (else merged film rating); lower-rating → lowest. When every candidate is unrated, prefer liked films (`likes/films.csv`). After rating (or the all-unrated liked boost), ties → latest review Date, then Name/Year. Exclude hiding the true count-top suppresses the panel. Also forces lower-rating charts to emit (lifts full-slate gate). Settings summary: Top review on → only `Top review: yes.` (implies reviews); off → only `Reviews: yes/no.`; never both. Paste: `Top review: yes` ⇒ both on; `Reviews: no` ⇒ both off; legacy dual lines still parse; missing Top review in older summaries → on.

## Rating scale display

Wizard / Actions / `ChartOptions.rating_scale` (env `LETTERBOXD_RATING_SCALE`). Choices **5**, **10**, **100**; default **5**. Wizard step is 2nd after Tops (Tops → Scale → Threshold → …). Every **displayed** rating / average number is `value × (scale/5)` on full-precision 0.5–5 means (never round-then-scale). After scaling, round by first match: scale ≥ 100 → integer; scale > 10 → 1dp; scale < 5 → 3dp; else (5–10) → 2dp. Tips/HTML/axes use that consistently. Internal ratings stay Letterboxd 0.5–5 for color mapping, ranking, thresholds, and fractional steps. Top review ★/½ stay on the 5-point value. Counts, ♥/≡, percentages, ranks, years are not scaled. Settings summary: `Scale: 5|10|100` (second after `Tops:`). Paste accepts it; legacy `10-point ratings: yes/no` maps yes→10, no→5 (missing legacy → 5).

## Viewing pace window

Wizard / Actions input `pace` / `ChartOptions.pace_months` (env `LETTERBOXD_PACE`). A whole number of months from **1** to **120**, or `all`; default **6**. Python keeps `all` as `None`. Wizard step `pace` sits between Search (keywords) and Period, for a ZIP and for `/charts`. Buttons 1 / 6 / 12 / 24 / All.

- Only `viewing_pace.png` and the four charts in columns (below) use it. `viewing_pace` in `letterboxd_calendar_charts.py` decides step, window, keys, mean and title. The chart functions only draw them.
- The step follows the span shown, after Pace, the period and the history: up to 1 month by day, up to 12 months by week, longer by month. The `grain` of the other calendar charts (45 days) has no say here.
- By day and week the window goes back N months from the latest dated entry. By month it is N calendar months. It never starts before the first entry. Weeks start on Monday; the first one counts from its Monday, but only entries of the selected period exist here. Empty steps are 0, and nothing follows the latest entry's step. Exception: `all` by month keeps the empty months at the edges of the period.
- Fewer than two points: no chart.
- The mean is per step (`/day`, `/wk`, `/mo`). The title says “last N months” only when the history fills them. The photo caption reads it from `viewing_pace_title` in `diary_summary.json`. `films_per_month` in the text report is `films_per_month()`: the whole period, per calendar month, whatever the chart shows.
- On `viewing_pace.png` only, each point can carry `♥ N` and `≡ M` above it: likes and reviews whose own `Date` falls in that same day, week or month. A zero is omitted. When both exist, likes sit on the lower line and reviews on the line above. Neighboring steps sit on two heights so the marks stay apart. Likes / Reviews off omit that mark. Pace counts and the mean line stay unchanged. Stacked pace charts stay unlabeled except for column totals.
- Point keys: `YYYY-MM` for a month, the Monday as `YYYY-MM-DD` for a week, `YYYY-MM-DD` for a day. In order and without gaps, empty steps included: the animation reads the step from the distance between keys (1 day, 7 days or a month). They stay when the window slides.
- Settings summary: `Pace: 6.` or `Pace: all.` right before `Period:`. Paste without it → 6. Read the field only there: the text report has a `Pace:` line of its own.
- The Worker leaves the input out when it is 6, so change that default in `letterboxd_options.py`, `letterboxd.yml` and `vm/letterboxd_genres.js` together. GitHub refuses a dispatch with an input the workflow does not have: merge a new input first, then run **Deploy worker**. GitHub allows 25 inputs; `letterboxd.yml` has 21. Saved settings that already chose 12 stay 12: a stored `pace: 12` is sent as `pace: "12"`.

### Viewing pace in columns

`viewing_pace_ratings.png`, `viewing_pace_decades.png`, `viewing_pace_genres.png` and `viewing_pace_countries.png`: the same steps, views and mean as `viewing_pace.png`, split into groups by `chart_viewing_pace_stack`.

- A column is as high as its views. `pace_segments` splits a view equally between the genres or countries of its film, so heights are never catalog hits.
- Genres and countries: the 10 with the most views in the window, by name when equal. The rest is `Other`, and so are names excluded in the settings. A view without data has a segment of its own (`No genre`, `No country`, `No year`, `Unrated`).
- The rating is the one of the diary entry, never the merged film rating. Its legend is fixed (`RATING_LEGEND_COLUMNS`): all ten ratings and Unrated, also those without views in the window, halves on the left and whole ratings on the right by half-star value. The labels follow the Scale setting. The decade comes from the year in the export, not from TMDB.
- Send each pace chart after its related charts: `viewing_pace.png` after the watch charts, rating and decade pace after those calendar charts, genre pace after the genre charts, country pace after the country charts. Genres and countries need TMDB, so those two stay in the TMDB part. Do not hold the calendar charts back for them.
- Titles and captions: `pace_titles` in `diary_summary.json` and `genre_summary.json`, by file name. An empty title means there is no chart.
- Every group shown has a piece in every step, also an empty one, so the keys of the columns have no gaps. Totals above the columns are all there or, where one does not fit, all left out. No numbers inside the pieces.
- No chart with fewer than two steps, or when no view has a named group.

## Single-message wizard

Customize / mode / step prompts edit **one** Telegram message in place (`editMessageText` + reply markup). Do not send a new bubble per step. Final “ZIP received. Building charts…” + settings summary may edit that same message (preferred) or stay a new message; prefer not leaving a trail of step bubbles. Copyable summary uses short labels (`Rewatches:`, `Exclude:`, `Search:`); paste accepts legacy `Rewatches in averages:`. The Tops…Period (+ optional No diary date) block is HTML `<pre>…</pre>` for tap-copy; the paste-settings footnote is `<i>…</i>` outside that block; `id:` stays outside. Same HTML `parse_mode` as wizard `<b>` prompts.


## Non-date quantitative count charts

Unit for bar lengths when the category is release metadata or person/genre/studio/language/country (not watch time): **catalog hits** = every diary row + one row per watched-only film already in the period-scoped catalog (`include_undated` still gates whether watched-only enter that catalog). Dated rows stack by watch year; undated rows use the `No date` segment (`UNDATED_WATCH_YEAR` in `letterboxd_palette.py`), painted with the logo charcoal gradient along the bar axis (not on the year colormap). Same unit as `genre_summary` count lists. The extra-stats **Rating distribution** bottom panel also stacks undated rated catalog entries (ratings.csv / watched-only rated) under **No date**; tip `%` / count / ♥ include them. Do **not** invent watch years for watched-only on watch-year / weekday / month / pace / most-often-in-diary charts (those stay diary-dated only).

## Rating-bar labels

In `chart_rating_hbar` (`scripts/letterboxd_top_charts.py`), `SHORT_BAR_NAME_CHARS` is 15.

- A bar that holds at least 15 name characters keeps the name inside. The name is ellipsized only when the full name does not fit.
- A shorter bar shows the first 15 characters and an ellipsis, and that label runs past the bar tip.
- The bold rating sits 0.14 data units past a normal bar tip (`mean_after_bar`).
- After an overflowing label, the rating keeps at least that same gap past the label: the pixel width of the 0.14 offset, and never under 12 px, plus half the name stroke so the halo is not part of the gap.
