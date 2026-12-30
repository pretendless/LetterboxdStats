# Agent notes

This file is for Cursor agents working in this repository. It is not user-facing. User-facing copy and `README.md` stay English and do not mention Telegram2Telemost. This file names the shared route and secrets so an agent does not break them. Names and locations only — never secret values.

## @lebxdbot

- Bot: `@lebxdbot`
- Commands: `/start` and `/stop` for everyone. `/login`, `/export` and `/logout` (see **Owner sign-in and export**), `/charts` and `/forget` (see **Owner export history (D1)**) only for owners; they stay out of the public menu and get no reply from other chats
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

- Module: `scripts/letterboxd_history.py` (ZIP, D1, comparison, copy), run by `scripts/letterboxd_history.mjs`. `letterboxd.yml` runs it in its own steps before the chart step: `is-owner`, then `compare` for owners only. Both have `continue-on-error`, so they cannot stop the charts.
- `letterboxd.yml` with `source=library` runs `rebuild` instead of `compare`: it writes the saved library as a ZIP in the runner's temp folder, and the chart step reads it from `LIBRARY_ZIP`. The chart scripts do not know the difference. The ZIP has no `profile.csv`, so it can never be compared or saved. Never upload it as an artifact.
- `/charts` starts that run after the usual wizard questions (`handleChartsCommand`, wizard state `source: "library"`). It is not in the menu, and non-owners get no reply. The Worker cannot see D1, so the job tells an owner with no saved library to send a full ZIP. A ZIP sent during the questions switches to the ZIP flow.
- `rebuild` sends one message before the charts: `freshness_message` in `letterboxd_history.py`. More facts about the data, such as a feed check, go into its `facts` and `note` arguments. If only this message fails to send, the charts still run.
- Diary and review rows of that ZIP follow Letterboxd's own order (`_row_order`). It decides ties such as two ratings of one film on one day.
- The chart step's log is public too. `publicStderr` in `letterboxd_genres_run.mjs` passes on code locations and error types only; the full error goes to the chat. Never print a title in the chart scripts.
- Owners: secret `LETTERBOXD_OWNER_IDS`, comma-separated Telegram ids, empty means nobody. Set it in Actions **and** on worker `t2t-box`. Never commit the ids and never use an Actions *variable*: variables are printed in the public log.
- Database `letterboxd-film-catalog`, id `af478048-65b8-4778-99dd-956a21da532c`. Tables `owner_export` and `owner_export_change`, from `db/migrations/`. The taste tables `watch`, `rating`, `like`, `review`, `import_batch` have no owner column: never write owner data there.
- The Worker has no D1 binding. The jobs use the HTTP API with `CLOUDFLARE_API_TOKEN` (needs Account, D1, Edit).
- `CLOUDFLARE_API_TOKEN` can also deploy the worker, and the chart step reads ZIPs from any user. Keep it out of that step, of job-level `env`, and of every process except `letterboxd_history` and the `targets` and `save` steps of `letterboxd_rss_poll`. A separate step is needed: a child process can read its parent's environment through `/proc`.
- Every statement filters by `owner_id`. Rows with `owner_export.seq` NULL are staged: ignore them.
- One written row per item. A secondary index on `owner_export_change` would double the write cost (Free plan: 100,000 rows written per day).
- An owner's history is bound to the username in `profile.csv`, because owners also receive other people's ZIPs as forwards. Do not drop that check.
- Logs are public: fixed words only, no ids, titles, ratings, review text, or database error text.
- RSS layer: `scripts/letterboxd_rss.py` (parsing, matching, no I/O), `scripts/letterboxd_rss_store.py` (D1) and `scripts/letterboxd_rss_poll.py` (the steps of a check, and all RSS chat copy). Tables `owner_feed` and `owner_feed_entry`, from `0002_owner_feed.sql`. Without them `/charts` uses the last ZIP and a check ends quietly. A save is one `D1.batch`, guarded by the owner's latest export and by `owner_feed.version`: keep both guards in every write, or `/forget` and a new ZIP can be undone by a running check.
- **Library history** → `migrate` runs every file in `db/migrations/` each time, so each statement must be safe to repeat (no `ALTER TABLE ADD COLUMN`). Run it after a merge that adds a file.
- `/forget` deletes the RSS tables too, and works before `0002` has run.
- `/forget`, then `/forget yes`, starts **Library history** (`library-history.yml`) with `forget`. Non-owners get no reply, and the command is not in the menu.

## RSS checks

- The Cron Trigger in `worker/wrangler.toml` starts `letterboxd-feed.yml` every 6 hours (`worker/src/feed_poll.js`). It is the worker's only schedule: keep it away from `/tg2tm`. `letterboxd.yml` runs the same three steps before `/charts`. Change both together.
- `targets` reads the usernames from D1, `fetch` makes the requests and parses the XML, `save` writes to D1 and sends messages. `fetch` gets no secret in its environment.
- `letterboxd-feed.yml` has no inputs and no `run-name`, because both are public. It takes the owners from the secret.
- One request per feed with the User-Agent `LetterboxdStats/1.0 (+repository URL)`. No retry. At most one redirect, only to https on `letterboxd.com`, and then the feed's own links must name the expected username. Never add a proxy, a browser User-Agent or anything else that gets around a refusal.
- A refusal (any 4xx except 404, 408, 410 and 429, or a Cloudflare challenge with any status) or a missing feed (404, 410) sets `owner_feed.stopped` and sends one message. After a refusal the other feeds of that run are skipped. Only a new full export starts the checks again: `stopped` counts only while `base_export_id` is the latest export. There is no command or manual reset.
- HTTP 429 is not a refusal at first, because runners share addresses. The other feeds of that run are skipped, `/charts` does not ask for 6 hours, and no run asks for any feed before the time in `Retry-After`. Three scheduled checks in a row with 429 stop the checks. `/charts` never counts, and any other answer to a scheduled check ends the row. A manual run of `letterboxd-feed.yml` counts as scheduled. The count is in `owner_feed.stopped` as `limited <count> <asked_at> <retry_at>`.
- Everything else (another redirect, 408, 5xx, timeout, broken feed) stores no entries, sends no message and waits for the next check. So the message before the charts always gives the last successful check, and says that newer entries may be missing when it is more than a day old. Keep both.
- A cached copy counts as made `Age` seconds ago, and one older than the last check is ignored. A missing entry counts as deleted only in checks at least an hour apart.
- Gap and stop messages are sent after the save, so they can be lost but not repeated. `/charts` shows the same facts each time.
- In the chart ZIP an entry that only the feed has gets the key `rss:<number>` and sorts after export entries of the same day.

## Worker secrets

On worker `t2t-box`:

- `LEBXDBOT_TOKEN`
- `TG2TM_TOKEN`
- `GHLEBXD_DISPATCH_TOKEN` — LetterboxdStats Actions read/write only
- `GHTG2TM_DISPATCH_TOKEN`
- `WEBHOOK_SECRET` — shared by both webhook paths
- `UPLOADER_SECRET`
- `LETTERBOXD_OWNER_IDS` — comma-separated numeric Telegram ids of the owners. Enables `/login`, `/export`, `/logout`, `/charts`, `/forget` and the RSS checks. Empty or missing means nobody. A secret, not a var: this repository is public and a deploy drops vars that are not in `wrangler.toml`. Never commit a real owner id
- `LEBXD_ACCOUNT_SECRET` — bearer secret of `POST /lebxd/account/*`, same value as the Actions secret

Var `LOGIN_CHAT_IDS` = `8502935020,5513343655`.

## GitHub Actions

Repository: `pretendless/LetterboxdStats`.

Secrets:

- `LEBXDBOT_TOKEN`
- `WEBHOOK_SECRET`
- `TMDB_BEARER_TOKEN`
- `CLOUDFLARE_API_TOKEN` — deploys the worker and reads/writes D1
- `CLOUDFLARE_ACCOUNT_ID`
- `LETTERBOXD_OWNER_IDS` — same value as on the worker. Used by the owner steps of `letterboxd.yml` and by `letterboxd-feed.yml`
- `LEBXD_ACCOUNT_SECRET` — same value as on the worker
- `LEBXD_SESSION_KEY` — encrypts owner sessions. Actions only; never put it on the worker

Chart workflow: `letterboxd.yml`. RSS checks: `letterboxd-feed.yml`. Owner sign-in and export: `letterboxd-account.yml`. **Deploy worker** publishes `t2t-box`.

## Owner sign-in and export

`/login` opens a one-time noVNC window on a runner's Chrome; the owner types the password there. The job then downloads the official export in the same window. `/export` repeats the download with the saved session. `/logout` deletes the session. Code: `worker/src/letterboxd_account.js`, `vm/letterboxd_account.js`, `scripts/letterboxd_account_*.mjs`.

- Run logs, inputs and artifacts are public. The only workflow input is a random job id. Upload no artifacts. Print fixed words only: never a chat id, link, cookie, page address or site error.
- The job never names a chat id. The worker takes it from the job record, and the ciphertext is bound to it.
- KV holds ciphertext under `lebxd:account:session:<chat id>`. The key is not on the worker.
- An exported ZIP, a login link or a session never goes to `LOGIN_CHAT_IDS`. Only manual uploads are copied there (`notifyLoginChatsOfUpload`).
- The job opens `/sign-in/` and `/settings/data/` only. No flag, header or script that hides automation, and nothing that clicks or solves a human check. A check during `/export` stops the job.
- Send the link only after `openRelay` proved it: the gate's `/up` answers through `https://t2t-box.prtndz.workers.dev/lebxd/window/<id>/`. The runner opens one outbound WebSocket to that worker. The Durable Object pipes bytes and must not log or store them. The one-time gate stays on the runner.
- Never accept a password in chat. Text after these commands is deleted, not read.
- `letterboxd.yml` masks `chat_id` and `file_id` before any step prints them. Keep that step first.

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

In-plot inset panels (**Most reviewed years**, genre swatch legends, **Top review**): fill with the same logo-background charcoal gradient as **No date** (`undated_charcoal_colormap` / `#2C3440` → `#14181C`, logo-native top→bottom) via `paint_inset_panel_logo_background` — opaque charcoal underlay + clipped gradient on the **same** rounded `FancyBbox` as the border (no black halo between stroke and fill). Seat with ~12 px margin from the axes edge (`INSET_PANEL_EDGE_PAD_PX`), not flush to corners. Default type ~8.5 / title 10 (`INSET_PANEL_FONTSIZE` / `INSET_PANEL_TITLE_FONTSIZE`) so panels read larger without crushing the chart. Most reviewed years / genre legends: top-left, panel bottom at the tallest-bar shelf, raise only to clear bars/tips (slight ylim / figure pad only as needed). Keep 5 rows per column with last-two rebalance (`inset_panel_column_sizes`). Multi-column mark lines size columns from measured text width, reserving at least 5 count digits so large ≡ / ♥ totals do not overlap the next column.

Engagement marks **everywhere** (inside bars/columns, tips, side/in-plot lists, titles, overflow labels, search if chart-side): ♥ = brand orange `#ff8000` (`MARK_LIKE_HEX`), ≡ = brand blue `#40bcf4` (`MARK_REVIEW_HEX`); keep bold ≡ where already bold. Never leave ♥/≡ white for contrast inside bars — rank/name/count digits may stay `ON_BAR` / tip colors, but split the text artist so marks get logo colors. Top review ★/½ string (including U+00BD `½`) is brand green `#00e054` (`MARK_STAR_HEX`) on its own line under the title. These brand hexes are distinct from the measured `LOGO_*_HEX` palette knots.

Watch-year stacks: dated years alone feed `categorical_positions` via `watch_year_palette`. `UNDATED_WATCH_YEAR` / **No date** is the logo-background charcoal gradient (`UNDATED_LOGO_TOP_HEX` `#2C3440` → `UNDATED_LOGO_BOTTOM_HEX` `#14181C`) — not a colormap slot and not solid white. Fill orientation follows the bar: **vertical** columns keep the logo axis (top→bottom); **horizontal** bars rotate 90° (left→right). Legend swatches always use the logo-native **vertical** gradient with `UNDATED_LEGEND_EDGE` on black.

## Rewatch averages toggle

Wizard / Actions / `ChartOptions.include_rewatch_in_averages` (env `LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES`). Default **false**: `merged_film_ratings` (one Name+Year). **true**: each rated diary row contributes via `ratings_for_averages` / `diary_rated_views_plus_gaps`. Threshold gates and `(n)` unique-film counts stay on unique rated films. Most often in the diary and search-keyword lists ignore this flag. Do not edit the vendored `tg2tm/` wizard for this.

## Likes / reviews display toggles

Wizard / Actions / `ChartOptions.show_likes` / `show_reviews` (env `LETTERBOXD_SHOW_LIKES` / `LETTERBOXD_SHOW_REVIEWS`). Both default **true**. When false, that mark is omitted everywhere (tips, titles, Most liked / Most reviewed, search lines, inside-bar labels) by clearing liked / reviewed keys before chart and search builders. Reviews off also skips the Top review wizard step and forces `show_top_review=false`. Settings summary: `Likes: yes/no.`; when Top review is off, `Reviews: yes/no.` (no Top review line). Paste accepts them (missing → yes).

## Top review panel

Wizard / Actions / `ChartOptions.show_top_review` (env `LETTERBOXD_SHOW_TOP_REVIEW`). Default **true**. Only offered when Reviews is on. Customize can turn it off. When true, listed ranking charts get an in-plot panel: film title (year), optional ♥ when that film is in likes/films.csv, optional pick-rating stars on their **own line below the title** (`★` × floor + `½` when fractional; omit the star line when unrated), review text truncated to `TOP_REVIEW_MAX_CHARS` (280) with ellipsis, and review Date. Corner: **bottom-right** on watches/count / Most often / higher-rating (panel bottom aligns with the last bar bottom); **top-right** on lower-rating (panel top aligns with the first bar top; raise on bar/tip overlap like other top insets). Keep side edge margin from plot edges. Walk drawn ranks (1, 2, …) to the first row with a qualifying review; omit only if none in the top have one. Among that row’s reviews: watches/count / Most often and higher-rating charts → highest `reviews.csv` Rating (else merged film rating); lower-rating → lowest. When every candidate is unrated, prefer liked films (`likes/films.csv`). After rating (or the all-unrated liked boost), ties → latest review Date, then Name/Year. Exclude hiding the true count-top suppresses the panel. Also forces lower-rating charts to emit (lifts full-slate gate). Settings summary: Top review on → only `Top review: yes.` (implies reviews); off → only `Reviews: yes/no.`; never both. Paste: `Top review: yes` ⇒ both on; `Reviews: no` ⇒ both off; legacy dual lines still parse; missing Top review in older summaries → on.

## Rating scale display

Wizard / Actions / `ChartOptions.rating_scale` (env `LETTERBOXD_RATING_SCALE`). Choices **5**, **10**, **100**; default **5**. Wizard step is 2nd after Tops (Tops → Scale → Threshold → …). Every **displayed** rating / average number is `value × (scale/5)` on full-precision 0.5–5 means (never round-then-scale). After scaling, round by first match: scale ≥ 100 → integer; scale > 10 → 1dp; scale < 5 → 3dp; else (5–10) → 2dp. Tips/HTML/axes use that consistently. Internal ratings stay Letterboxd 0.5–5 for color mapping, ranking, thresholds, and fractional steps. Top review ★/½ stay on the 5-point value. Counts, ♥/≡, percentages, ranks, years are not scaled. Settings summary: `Scale: 5|10|100` (second after `Tops:`). Paste accepts it; legacy `10-point ratings: yes/no` maps yes→10, no→5 (missing legacy → 5).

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
