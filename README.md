# LetterboxdStats

[@lebxdbot](https://t.me/lebxdbot) turns a Letterboxd export ZIP into dark-theme charts. The main way to see them is the Telegram Mini App: open it from the bot, upload the ZIP, and the charts appear in the app. Reopen the app later and the last result is still there. **STATS** can add new diary rows from that account’s public RSS feed.

The same bot still accepts the ZIP in the chat and posts the charts there.

## Mini App

In a private chat, `/start` shows **Open app**. That button opens `https://t2t-box.prtndz.workers.dev/app`. The page has to be opened from Telegram. A group chat keeps the ZIP prompt and has no Mini App button.

The start screen asks for the export: Letterboxd → Settings → Import & Export → Export Your Data. **Choose ZIP** uploads it (up to 24 MB) and starts a chart run. A progress bar follows the job and names the current step, including TMDB counts when that lookup is running. The open page keeps asking until the run finishes, then shows the charts. **STATS** starts another run from the saved library. Both **STATS** and a new ZIP ask before they replace the charts on screen.

![Mini App start screen with the Letterboxd photo, STATS, Choose ZIP, and the export path](docs/images/mini-app-start.png)

*The start screen. **Choose ZIP** uploads an export. **STATS** rebuilds from the saved library. Scroll down for charts.*

The gear opens **Settings**. The same fields as the chat wizard are saved for that Telegram account: Tops, Scale, Threshold, Rewatches in averages, Likes, Reviews, Top review, Exclude, Search, Pace, Period, and No diary date when a date range is set. Owners also see **NoRSS**. The next **STATS** or ZIP run uses those settings.

![Mini App Settings list with Tops, Scale, Threshold, likes, reviews, Pace, and Period](docs/images/mini-app-settings.png)

*Settings. Each row opens that field. Owners also see **NoRSS**.*

Opening the app again restores a run that is still building, or the last completed charts. Each Telegram account keeps its own ZIP, library, settings, and last result. Charts of a Mini App run stay in the app.

![Mini App chart gallery after a run, showing synthetic watches-by-year and weekday charts](docs/images/mini-app-gallery.png)

*After a run, the charts fill the page. These pictures come from synthetic data, not a real export.*

A ZIP upload charts that export. Later **STATS** reads the saved library and, when the ZIP has a Letterboxd username, that account’s public RSS feed. The app shows a note when the feed was not read, when newer entries may be missing, or when the feed is off. A new ZIP turns the feed back on. There is no schedule: the feed is read when **STATS** runs.

Owners get the same short animations as in the chat when a chart changed. The app plays them muted and looping. A chart that did not change stays a still picture. If an animation could not be made or stored, the still chart is shown, with a note.

Search keywords are stored with the other settings. A chat run then sends the numbered film lists.

## What the charts look like

The images below come from synthetic data, not a real export. The same charts appear in the Mini App and in the chat.

![Bar chart of film watches per year; tips show bold ♥ N / ≡ M counts, Most reviewed years panel, then count and a bold colored average](docs/images/watches-by-year.png)

*Watches per year. Above each bar: bold `♥ N ≡ M` when likes fall among that year’s watches or reviews were logged in that year (`reviews.csv` Date), then the white count and the bold colored average. When any year has reviews, an in-plot **Most reviewed years** panel ranks those years by the same tip counts (top-left at the tallest-bar shelf, raised only to clear bars/tips; five rows per column, wrapping right; a short final remainder of 1–3 rebalances the last two columns, e.g. 11 → 5|3|3). Five years use the even palette midpoints (not the three logo knots alone).*

![Weekday and month bar charts stacked by watch year, with Most liked and Most reviewed side lists](docs/images/weekday-month-by-year.png)

*When you watch: weekdays and months, stacked by watch year. Tips are the same count + average pair, with bold `♥ N` / `≡ M` on a line above (`≡` buckets use review Date). The right column is Watch year, then **Most liked weekdays** / **Most liked months**, then **Most reviewed** for each.*

![Horizontal bars of the best-rated release years with ♥ / ≡ in the labels and averages at the tip](docs/images/release-years-higher-rating.png)

*Release years with the highest average rating, among years with at least 4 rated films. Bar color follows the rating scale on the left. Short year names keep `♥ N` / `≡ M` with the rank label; the tip is the bold colored mean and `(n)` unique rated films, past any overflowing label.*

![Directors with the lowest average rating; short bars overflow fifteen letters; bold ♥ / ≡ counts sit in the name](docs/images/directors-lower-rating.png)

*Directors with the lowest average rating (at least 4 rated films). A bar too short for 15 name letters shows the first 15 and an ellipsis, then bold `♥ N` / `≡ M`, overflowing right so the tip stays clear. Longer bars keep the label inside and ellipsize the name earlier so the metrics still fit.*

![Twenty directors from a 4.80 average down to 1.00, with bold ♥ / ≡ counts and a smooth purple-to-burgundy scale](docs/images/directors-higher-rating-20.png)

*A top 20 across the rating scale (at least 4 rated films): one smooth blend from purple at 4.80, through logo blue, green, and orange, to burgundy at 1.00. Short bars overflow fifteen letters; bold `♥ N` / `≡ M` sit in the label when present.*

![Line chart of average rating by month, with a colored dot, mean above, and (n) below](docs/images/average-rating-by-month.png)

*Average rating over the watch months: a line, a dot colored on the rating scale, the mean above the marker, and `(n)` rated diary rows below it.*

![Line chart of films watched in each week of the last 12 months, with dots and a dashed mean](docs/images/viewing-pace.png)

*Viewing pace, here the last 12 months by week (the **Pace** setting). The dashed line is the mean per week. Above each point, `♥` and `≡` count likes and reviews made in that same week, on two lines when both exist. A week with none of one mark leaves that mark out.*

![Stacked columns of films watched in each week of the last 12 months, colored by genre](docs/images/viewing-pace-genres.png)

*The same pace split by genre. A film with several genres is shared equally between them, so a column is as high as the views of its week. There is one such chart each for ratings, release decades, genres, and countries.*

![Two stacked bar charts: films by release decade, and rating distribution with No date](docs/images/extra-stats-decade-rating.png)

*Release decade (catalog hits) and rating distribution (dated diary ratings plus undated rated catalog under **No date**). Watch years color the stacks; **No date** is the logo charcoal gradient (top→bottom on these columns). Decade tips show `♥` / `≡`, count, and average; rating tips are bold `NN.NN%` plus `(count)`. **Most liked** and **Most reviewed** sit under the Watch year legend.*

![Horizontal bars of watches by genre, stacked by watch year, with No date and Most liked / Most reviewed](docs/images/watches-by-genre.png)

*Watches by genre (catalog hits), stacked by watch year, with undated rows in the **No date** charcoal segment (left→right on horizontal bars). Tips are count + average + inline `♥ N` / `≡ M`. The side panel lists **Most liked** and **Most reviewed** under Watch year.*

![Stacked columns of watches by genre within each watch year, red-to-violet genre spectrum, top-left legend](docs/images/watches-by-genre-and-year.png)

*Watches by genre and year. Segments stack bottom→top in red→violet genre colors from one run-wide map (same genre → same hex on the decade chart too). The in-plot legend sits top-left at the tallest-stack shelf (raised only to clear tips), five rows per column with last-two rebalance.*

![Stacked columns of watches by release decade and genre with matching spectrum colors](docs/images/watches-by-release-decade-and-genre.png)

*Watches by release decade and genre. Genre colors match the genre×year chart; stack and legend order follow the same red→violet spectrum among the genres shown.*

![Horizontal bars of films that appear more than once, with ♥ / ≡ on titles](docs/images/top-rewatches.png)

*Films logged more than once, stacked by watch year. Titles append `♥` / `≡` when liked or reviewed. The tip is count + average (mean of every rated diary row for that film, rewatches included). The side panel keeps **Watch year**; **Most reviewed** (bold `≡` + count) lists library-wide films with more than one review row and is omitted when none qualify. There is no Most liked list on this chart.*

## Telegram chat

`/start` asks for the Letterboxd export ZIP. In a private chat it also offers **Open app**. After the ZIP, the bot asks a few questions in one message, then posts a short summary and the PNG charts in the same chat. `/stop` clears the questions and stops a chart run that is already going.

| Command | What it does |
| --- | --- |
| `/start` | Asks for the ZIP. Default uses the usual settings. Customize walks the same fields as Mini App Settings. Paste settings reuses a previous `Tops: Scale: … Period:` summary. |
| `/start letterboxd` | The same wizard. This is what `https://t.me/lebxdbot?start=letterboxd` opens. |
| `/stop` | Clears the wizard. If a chart run is already in GitHub Actions, it stops that run. |

The bot's owners also have `/charts`, `/test` and `/forget`, see [Export comparison](#export-comparison-owners-only), and for now [`/logout`](#removed-owner-sign-in-and-export). Everyone else sends the ZIP.

Dates are month before year. `2021-06.2022` means 2021-01-01 through 2022-06-30. A year is that whole year. A month is `06-2012` or `June 2012`. A day is `15-06-2012` or `15.06.2012`.

![Bot message asking for the watch period, with year and preset buttons](docs/images/wizard-period-step.png)

*The wizard asks one question at a time. Tap a button or type a reply.*

## Settings

Mini App **Settings** and the chat **Customize** path use the same fields. Defaults: Tops 20, Scale 5, Threshold 4, rewatches out of averages, likes and reviews on, Top review on, no exclusions, no search keywords, Pace 6, the full watch period.

After the ZIP in the chat, the mode step offers **Default**, **Customize**, and **Paste settings**. Paste settings asks for a previous settings paragraph (the line that starts with `Tops:` and ends with `Period:`; when the period is a date range it may also include `No diary date:`). Extra text around that paragraph is fine. A bad paste stays on that step and asks again. The bot’s own summary is compact (`Tops: Scale: Threshold: Rewatches: Likes: … Exclude: Search: Pace: Period:`), shown as a monospace copyable block in Telegram, puts count-top filters and keywords under `Exclude:` (e.g. `Exclude: USA, Drama, "Wood".` when those are filtered out; `Exclude: none.` when nothing is), uses short `Search:` for film-list keywords, and ends with an italic note (outside the code block) that you can paste the summary into Paste settings later. Paste accepts `Rewatches:` and older `Rewatches in averages:`. Older summaries with separate `USA: yes/no` fields still parse.

On **Customize**, after top size comes **Scale** (5 / 10 / 100, default **5**): tip and axis numbers use `value × (scale/5)` on full-precision 0.5–5 means, then round (scale ≥ 100 → integer; > 10 → 1dp; < 5 → 3dp; else 2dp). Colors, ranking, and thresholds stay on the internal scale. Top review ★/½ stay 5-point. Settings summary: `Scale: 5|10|100.` right after `Tops:` (no `10-point ratings:` line). Paste accepts `Scale:`; older `10-point ratings: yes/no` maps yes→10, no→5; when both appear, Scale wins. Invalid Scale stays on the paste step with an error.

After Scale and the rating-count threshold, the wizard asks whether **previous / rewatch diary views** should count in average ratings.

| Choice | What happens |
| --- | --- |
| **No** (default) | One rating per unique film (Name+Year): latest diary rating, else `ratings.csv`. Rewatches do not inflate averages; they clutter the statistics. |
| **Yes** | Each **rated diary row** contributes to qualitative means (including rewatches). Same spirit as the tip mean on **Most often in the diary**, applied to Average rating by …, higher/lower rating tops, colored averages on count bars, decade/year averages, and the diary summary mean. |

The rating-count **threshold** still needs that many **unique rated films** (Name+Year), not rated diary rows. On count / watch bars whose category is **not** a watch date (release decade or year, genre, director, actor, studio, country, language), bar **lengths** are **catalog hits**: every diary row plus one for each watched-only film in the period-scoped catalog. Undated catalog rows stack under **No date**. The extra-stats rating distribution includes undated rated catalog entries under **No date** as well. Charts that need a watch date (watch year, weekday, month, viewing pace, most often in the diary / rewatches) stay diary-dated only. Only how the **mean** is computed changes when Yes.

**Most often in the diary** always uses all rated diary rows for its tip mean — this setting does not change that. **Search-keyword** film lists always list every view’s rating slot; the toggle does not change those lists. Watch-time average charts that already mean over each rated diary row in its watch bucket stay as they are.

Next, two yes/no questions: **Show likes (♥)?** and **Show reviews (≡)?** Both default to **yes** (same as Default mode and when unset). **No** on likes omits ♥ everywhere — tips, titles, Most liked panels, Top review panel titles, search hearts, and inside-bar ♥. **No** on reviews omits ≡ everywhere — tips, Most reviewed, search ≡, and inside-bar ≡ — and skips **Show top review?** (forces Top review off). The settings summary records `Likes: yes/no.` and, when Top review is off, `Reviews: yes/no.`; Paste settings accepts those fields (older summaries without them keep both on).

When reviews are on, **Show top review?** (default **yes**; Customize can disable). **Yes** draws an in-plot panel on listed ranking charts (Most often in the diary; release years / genres / countries / directors / actors / languages / studios — watches and higher/lower rating). Corner: bottom-right on watches/count / higher-rating; top-right on lower-rating. The panel walks the drawn top for the highest-ranked row that has a review, then picks among that row’s reviews: highest review/film rating on watches/count tops (and Most often) and on higher-rating charts; lowest on lower-rating charts; when every candidate is unrated, liked films first; then latest review Date (then Name/Year). Text is truncated to 280 characters; the panel shows film title (year), ♥ when that film is liked, pick rating as ★/½ on the next line when rated (omitted when unrated), and review date. If Exclude removes the true top on a count chart, the panel is omitted. **Yes** also lifts the full-slate gate so lower-rating charts still emit. Settings summary: when Top review is on, only `Top review: yes.` (implies reviews on); when off, only `Reviews: yes/no.` — never both lines. Paste: `Top review: yes` turns both on; `Reviews: no` turns both off; legacy dual lines still parse. Missing Top review in older summaries → on (same as Default).

Next, the wizard asks whether to remove some rows from the **watch-count** tops.

| Choice | What happens |
| --- | --- |
| **No** (default) | Keep every row. Same as including USA, English, Drama, and Comedy, and adding no exclude keywords. Then ask about search keywords. |
| **Yes** | Ask the toggles below, then optional exclude keywords, then search keywords, then Pace and the watch period. |

Built-in toggles (only on the **Yes** branch):

- **USA** — drop the United States from the country watch top
- **English** — drop English from the language watch top
- **Drama** / **Comedy** — drop those genres from the genre watch charts

**Exclude keywords** come next on the Yes branch. Send one word or phrase per message (actor, director, studio, genre, language, country, or **release year** such as `2001`). Matching is case-insensitive against the **row name on the chart**. Tap **Done** when finished. They do **not** change the watch-year axis or the date-range step.

These exclusions apply only to **count / watches** tops (genres, countries, directors, actors, languages, studios, release years by watches, rewatches, and the stacked genre charts). **Average-rating** tops (higher / lower) stay unchanged.

**Search keywords** are a separate optional step after exclusions (or after answering No to remove rows). They do not hide chart rows. If you add any, then **after every chart PNG** a chat run sends a text list per search keyword: every catalog film (same period / undated rules as the charts) where that keyword is a case-insensitive substring of film metadata — genre, director, top-5 billed actor, studio, country, language, or **release year**. The list is split into sections headed by match site (that fixed order); under each header films are numbered `1.`, `2.`, … and a film that matches several fields appears under each. Line shape: `1. Name (Year): 5, —, 3.5` (colon before ratings; `—` only for empty watch slots); a `♥` (U+2665) after the year marks films liked in `likes/films.csv`, and a `≡` (U+2261) marks films with a row in top-level `reviews.csv`. Diary watches are oldest→newest by Watched Date; a diary row without Rating falls back to `ratings.csv` for that title, else `—`. A film with no diary rows (watched-only / ratings-only) gets one slot: `ratings.csv` or `—`. Empty sections are omitted. Skip or add none → no lists. Cap is the same as exclude keywords (20 words, 40 characters each). Mini App Settings can store the same keywords; the numbered lists are a chat message.

Bar and column charts label each bar with the **count** and the **average rating** (a dash when the average is below the threshold or missing). Exceptions: the Letterboxd rating distribution in extra stats shows each bucket’s **percent of all ratings on that chart** (bold, two decimal places) plus the absolute count in parentheses (`NN.NN% (count)`; the rating is already the x-axis); Viewing pace shows only the like and review counts of that step, and its versions in stacked columns show only the count. Scatter/dot **Average rating by …** charts put the mean above the marker and the rated-film count in parentheses below it. **Most often in the diary** keeps diary-row counts, and its average tip is always the mean over all rated diary watches of that film (including rewatches), independent of the customize toggle.

**Liked hearts** (`♥`, U+2665 only — never emoji) come from film-level `likes/films.csv` (Name+Year), scoped like the charts. Film-title bars (for example **Most often in the diary**) append `♥` after the visible title, including after a `...` truncation. Average-rating category bars (genres, directors, actors, …) show `♥ N` beside the name when that row’s average set includes N > 0 liked films. Quantitative count tips add `♥ N` only when N > 0: **inline** after count + average on horizontal bars; on a **separate** tip line above the pair on vertical columns. Charts that already show a **Watch year** legend also get a **Most liked** side list under it: top N positions by liked-film count (`1. Name ♥ 12` with bold mark and count); omitted entirely when nothing is liked. The list is a compact text block with tight line spacing (not stretched to bar height). The combined weekday + month figure uses two lists instead of one mixed ranking: **Most liked weekdays** (every weekday with likes, up to all seven) and **Most liked months** (capped by the customize top size). A list with no likes is omitted.

**Review marks** use bold `≡` (U+2261 IDENTICAL TO — never emoji; no VS15), same weight emphasis as bold `♥ N` on average labels. Source is top-level `reviews.csv` (unique Name+Year for presence; not `likes/reviews.csv`). Layout matches likes: bare `≡` after film titles (including after truncation), bold `≡ M` on average-rating category labels when M > 0, bold inline after count+avg on horizontal tips, and on a separate tip line on vertical columns (combined as `♥ N ≡ M` when both apply). Charts with a Watch year legend also get **Most reviewed** directly under **Most liked** (same top-N / weekday+month split rules, compact line spacing; bold `≡` + bold count), except **Most often in the diary**, which has no Most liked list and ranks **Most reviewed** library-wide by review-row count (only films with more than one review). **Film watches by year** adds an in-plot **Most reviewed years** panel (same date-bound tip counts; top-left at the tallest-bar shelf and raised only on overlap; five rows per column wrapping right, with a short final remainder of 1–3 rebalanced across the last two columns; omitted when no year has reviews). Genre×year and decade×genre stacks share one run-wide red→violet genre color map (same name → same hex); stack and legend order follow that spectrum among the genres shown. Watch-date chart tips / Most reviewed buckets use each review’s own `Date`. Search-keyword HTML bolds the mark. DejaVu Sans has the glyph (same face as ♥).

**Pace** comes after the search keywords, right before the watch period: how many months **Viewing pace** shows. Buttons 1, 6, 12, 24 and All, or a typed number from 1 to 120. The default is **6**. **All** shows the whole watch period. Four more charts show the same pace in stacked columns: by rating, by release decade, by genre, and by country.

The shorter the time shown, the finer the step:

| Time shown | Step | Mean |
| --- | --- | --- |
| Up to 1 month | day | `mean 0.8/day` |
| More than 1 and up to 12 months | week | `mean 3.8/wk` |
| More than 12 months | month | `mean 16.9/mo` |

- The time shown can be shorter than the setting: a short watch period or a short history gets the finer step too.
- By day and by week the months are counted back from the latest dated diary entry in the watch period. By month they are calendar months.
- A week starts on Monday. The first week is counted whole, unless the watch period starts inside it.
- Days, weeks and months without views stay as 0. Nothing is shown after the day, week or month of the latest entry. Only All by month also keeps the empty months of the watch period.
- The title names the step, and the number of months when the history fills them. Only the pace charts change, and the films per month in the text report stay the mean of the whole period.
- With entries on one day only, there is no pace chart.
- In the stacked charts a column is as high as the number of views, with that number above it when all of them fit. A film with several genres or countries is split equally between them. The 10 most common genres or countries of the time shown have a color; the rest, and the names left out under **Exclude**, are **Other**. Views without data are **No genre**, **No country**, **No year**, or **Unrated**.
- The rating is the one given with that diary entry, shown on the chosen scale.
- **Viewing pace** comes after the watch charts. The charts by rating and by release decade come after those calendar charts. Those by genre and by country need TMDB and come after the genre charts and the country charts.
- Settings summary: `Pace: 6.` or `Pace: all.` right before `Period:`. A pasted summary without it means 6. An invalid value stays on the paste step with an error.
- Owners may also see `NoRSS: yes.` after the period. A summary without that line means NoRSS is off.

## Charts

The report is a set of PNG charts: calendar (watches, pace, weekdays), extra stats, and TMDB tops for genres, countries of origin, directors, actors, original language, and studios. A Mini App run shows them in the app. A chat run posts them in the chat. On a bar chart the tip shows the count and a bold colored average (or a dash); on a rating bar the tip also keeps the rated-film count in parentheses. On an Average rating by … scatter chart the mean sits above the marker and `(n)` below it. The Letterboxd rating distribution tip is bold `NN.NN%` plus `(count)` for that bucket’s share of all ratings on that chart (not the star rating). A name stays inside its bar and is shortened with an ellipsis only when it does not fit. A bar too short for 15 characters shows the first 15 characters and an ellipsis, running past the end of the bar.

Every chart uses one palette. The anchors are the three logo circles, measured from the non-overlapping interior of each circle: blue `#3FB7EB` at 0.15, green `#03E53E` at 0.35, and orange `#FC7A02` at 0.8. The blend is a straight line in OKLab between five knots: deep purple `#5922BF` at 0, those three logo colors, and deep burgundy `#890E3A` at 1. The uneven spacing keeps the scale from looking uniform. A rating uses the whole range in reverse: 5 maps to 0 (deep purple) and 0.5 maps to 1 (deep burgundy). An ordered series (watch years, ranked genres), earliest or lowest first, is logo green for one value, logo blue and orange for two, and the three logo colors for three. Four or more values use the even bin midpoints `(i + 0.5) / N`, across the whole palette, with no bend toward the logo colors. Four values are 0.125, 0.375, 0.625, and 0.875. Seven values are 0.5/7, 1.5/7, 2.5/7, 3.5/7, 4.5/7, 5.5/7, and 6.5/7. On watch-year stacks, **No date** (undated catalog rows) uses the Letterboxd logo-background charcoal gradient (`#2C3440` → `#14181C`) — not a position on that purple→burgundy year scale and not solid white. Vertical columns keep the logo top→bottom axis; horizontal bars rotate it 90° to left→right. Legend swatches use the logo-native vertical gradient with a thin border on the dark chart surface. In-plot panels (Top review, Most reviewed years, genre legends) fill with the same logo-background charcoal gradient as **No date** (`#2C3440` → `#14181C`, top→bottom).

Example title: Studios — lower rating (at least 4 rated films).

## Export comparison (owners only)

For the Telegram ids in `LETTERBOXD_OWNER_IDS`, the bot also remembers the library. The first export is saved as the baseline. Each later ZIP sent in the chat gets a message with what changed since the previous one: new watches and rewatches, changed ratings, new and removed likes, new and edited reviews, removed entries, total films, and the average rating. It always covers the whole library, whatever period or filters the charts use. Lists show 20 rows each. A Mini App run keeps its result in the app.

- In the chat, an older ZIP, or one from another Letterboxd account, is not saved. Sending the same ZIP again repeats its comparison. A Mini App ZIP replaces that Telegram account's saved library, including an older export of the same Letterboxd account.
- Stored per owner: diary, watched films, ratings, likes, and reviews with their text. The watchlist, lists, comments, and profile details other than the username are not stored.
- `/forget` deletes the saved history and the RSS entries after a confirmation.

`/charts` builds the charts from this saved library, without a new ZIP. It asks the same questions as after a ZIP. If nothing is saved yet, it asks for a full export ZIP. The text comparison comes only with a ZIP sent in the chat, and it compares that ZIP with the previous full export. RSS entries are not in a ZIP run: they appear when you use `/charts` or the Mini App **STATS** button.

`/test` is the same charts and the same animations, for owners only. It compares the current saved library (the last ZIP plus RSS entries since then) with that ZIP, so the change is everything since the export, not only since the last `/charts`. It does not replace the library that the next `/charts` animates from. If nothing changed since the ZIP, the charts come as pictures.

Owners also have **NoRSS** in Settings and in Customize. It is off by default. When it is on, the Mini App **STATS** button and `/charts` use the same path as `/test`. The copyable summary may include `NoRSS: yes.` or leave that line out. Paste accepts both; a missing line means off.

When something changed since the owner's last `/charts` or full ZIP, the charts it changed come as short animations without sound, from the earlier chart to the new one. A ZIP upload animates from the previous full export to the new one. `/charts` animates from the library the last `/charts` or ZIP left, including RSS entries stored since then. In the chat, the caption says what happened, for example `Since 20 December 2026: 3 changed, 1 new, 1 left`. Charts that did not change come as pictures. Each changed chart is sent only as its animation. The Mini App plays the same animations in the gallery. The new charts are drawn with the settings of this run. A Mini App run reuses the last result's pictures as the earlier chart when they match that library and those settings, and draws the earlier library again when they do not. A chat run draws both. An animation that could not be made in time, or that Telegram refused, is a picture as well. There are no animations for the first export, for a chat ZIP older than the saved baseline, or when nothing changed. A Mini App ZIP animates from the previous full export even when the new export is older. To turn them off, set `LETTERBOXD_ANIMATIONS` to `"off"` in `.github/workflows/letterboxd.yml`.

Between two exports the bot adds new diary entries from a public Letterboxd RSS feed. Owners get that on `/charts` or `/test`. Anyone who uploaded a ZIP in the Mini App gets it on **STATS**. The username comes from that account's last export. A ZIP upload still charts only that ZIP. Before the charts, a chat run says when the last full export was made and when the feed was last read successfully. `/charts` then says how many entries arrived since the previous check. `/test` says how many arrived since the export. If the feed could not be read this time, it says so and uses what is saved. The Mini App shows the same kind of note on **STATS**.

- The feed shows only about 10 of the newest entries. After more than that between two checks, some may be missing. The bot says so until it gets a new ZIP.
- Only an export brings films marked watched without a diary entry, ratings and likes without one, removed likes, tags, and changes to older entries. A new export wins over everything the feed showed before it.
- If Letterboxd refuses the request or has no feed for that username, the bot stops reading it and says so before the charts. The next new export turns it on again. After a change of username, an owner sends `/forget yes` first. A Mini App upload of a different Letterboxd account replaces that Telegram account's saved library.
- If Letterboxd answers “too many requests” and names a time, the bot does not ask again before it.

Chat ZIP runs for anyone who is not an owner still store nothing. A Mini App upload stores that Telegram account's library so later **STATS** can add RSS diary rows. Each Telegram account keeps its own library. An unset `LETTERBOXD_OWNER_IDS` turns owner `/charts` off. The [film cache](#film-cache) is shared by all runs and holds only film details from TMDB.

## Film cache

The bot keeps what TMDB answered about a film in Cloudflare D1, so later chart runs do not ask for that film again, not even to find it by title and year. Only new films, incomplete answers and expired films go to TMDB. The cache works for every chart run, from a ZIP and from `/charts`.

- Stored per film: title and year as in the export, TMDB id, title and year, genres, countries, studios, original language, directors, the top-5 billed actors, and the day it expires. Nothing says who watched it.
- A film is kept for 170 days, because the [TMDB API terms](https://www.themoviedb.org/api-terms-of-use) do not allow more than 6 months. A film that TMDB does not have, or has without genres, countries or a director, is asked for again after 14 days. A failed request is never stored as “not found”. Each chart run deletes the expired films.
- If the database does not answer or the table does not exist yet, the charts ask TMDB for every film.
- The run page of **Letterboxd** shows the result, for example `TMDB cache: 3500 of 3500 films from the cache, 0 fetched, 0 failed. TMDB requests: 0`.

## Bot profile

An empty chat shows the description below, with Telegram's own Start button under it. That button is part of the Telegram app. A tap sends `/start`, which opens the wizard and, in a private chat, **Open app**.

**Setup bot** writes the description, the short description, and the `/start` and `/stop` menu. The display name stays whatever BotFather already has. Run **Setup bot** once after this is on `main`. It does not publish the worker and it does not register the webhook.

Description (what Telegram shows on an unused/empty chat, and “What can this bot do?”):

> Letterboxd Stats (@lebxdbot) builds charts from a Letterboxd export ZIP.
>
> /start, then the ZIP. Default, Customize, or paste settings. Customize edits one message: tops 1–100, scale 5/10/100, threshold, rewatches in averages, likes (♥), reviews (≡), Top review, Exclude on count tops, Search keywords, Pace months, watch period. /stop leaves the questions. A started chart run stops too.
>
> Author:
> https://www.last.fm/user/pretendless
> https://vk.com/prtds
> https://t.me/prtdz

Short description (profile page / shared-link blurb only, ≤120 chars — not the empty-chat card; one Telegram contact here, full https URLs in the long description):

> Letterboxd Stats. Charts from a Letterboxd export ZIP. /start opens the wizard. Contact: @prtdz

Commands: start — Start a Letterboxd chart report. stop — Cancel the wizard or a running report.

If the live chat still answers in Russian, also run **Deploy worker**. Those replies are already English on `main` and reach Telegram only after that deploy. **Set webhook** registers `https://t2t-box.prtndz.workers.dev/lebxd` and refreshes the same command menu.

## Removed: owner sign-in and export

The bot used to open a remote browser for signing in to Letterboxd (`/login`) and download the export itself (`/export`). Letterboxd shows a human check to those requests, so both are gone. The RSS checks and `/charts` replace them; see [Export comparison](#export-comparison-owners-only). An owner who sends either command gets one reply that points to `/charts` and the ZIP.

`/logout` stays for now. It deletes the Letterboxd sign-in that an earlier `/login` saved for that owner. Without it, a saved sign-in disappears 90 days after it was saved. Nothing reads it any more. `/logout` does not sign out on Letterboxd itself, and it keeps the saved library.

## Configuration

Webhook: `POST https://t2t-box.prtndz.workers.dev/lebxd` on the Cloudflare worker `t2t-box`. The Mini App is served from the same worker at `/app`.

GitHub Actions secrets on this repository:

| Secret | Used by |
| --- | --- |
| `LEBXDBOT_TOKEN` | Chart workflow `letterboxd.yml` (download a chat ZIP and send chat charts) |
| `WEBHOOK_SECRET` | **Set webhook** |
| `TMDB_BEARER_TOKEN` | Chart workflow (TMDB Read Access Token, not an API key) |
| `CLOUDFLARE_API_TOKEN` | **Deploy worker**, **Library history**, Mini App ZIP and chart files, and the owners' and film cache steps of the chart workflow. Needs Account → D1 → Edit besides the deploy permissions |
| `CLOUDFLARE_ACCOUNT_ID` | **Deploy worker**, **Library history**, Mini App ZIP and chart files, and the owners' and film cache steps of the chart workflow |
| `LETTERBOXD_OWNER_IDS` | Chart workflow: Telegram ids that get the export comparison, `/charts` and `/test`, comma-separated. A secret, not a variable |

Cloudflare worker `t2t-box` secrets used by this bot:

| Secret | Role |
| --- | --- |
| `LEBXDBOT_TOKEN` | Telegram bot token, and Mini App session checks |
| `WEBHOOK_SECRET` | Check on `POST /lebxd` |
| `GHLEBXD_DISPATCH_TOKEN` | Starts and cancels `letterboxd.yml`, starts `library-history.yml` |
| `LETTERBOXD_OWNER_IDS` | Same ids as in Actions. Enables `/charts`, `/test`, `/forget` and `/logout`. Empty means nobody |

Do not put secret values in git.

## Develop

Checks without Cloudflare and without tokens, Node 22:

```bash
cd worker
npm ci
npm test
```

Export comparison against a local SQLite copy of the schema, with synthetic exports:

```bash
pip install -r scripts/requirements-letterboxd.txt
python3 scripts/test_letterboxd_history.py
```

RSS feed: parsing, storage, and the steps of a check against a local server:

```bash
python3 scripts/test_letterboxd_rss.py
python3 scripts/test_letterboxd_rss_store.py
python3 scripts/test_letterboxd_rss_poll.py
```

Charts from the saved library against charts from the export, with a fake TMDB (about two and a half minutes):

```bash
python3 scripts/test_letterboxd_library.py
```

The library from the owner's previous run: the steps of `letterboxd.yml` before the charts, against a local server (needs Node.js):

```bash
python3 scripts/test_letterboxd_previous.py
```

Names of the moving parts of every chart, the capture hook, and the order of equal rows (about two minutes):

```bash
python3 scripts/test_letterboxd_capture.py
```

Chart animation: redrawing every chart from its parts, moving rows, sliding days, weeks and months, and the MP4 (about two minutes, needs ffmpeg):

```bash
python3 scripts/test_letterboxd_animation.py
```

The whole chart job with animations: what an owner gets, what everyone else gets, and every way back to pictures, with a local stand-in for Telegram (about eight minutes, needs Node.js and ffmpeg):

```bash
python3 scripts/test_letterboxd_animations.py
```

Film cache: chart runs with and without it, against a local server and a fake TMDB (about three minutes):

```bash
python3 scripts/test_letterboxd_film_cache.py
```

## Workflows

Manual workflows, after merge to `main`:

1. **Deploy worker** — publishes worker `t2t-box`, including the Mini App. Needs `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.
2. **Set webhook** — points @lebxdbot at `https://t2t-box.prtndz.workers.dev/lebxd`.
3. **Setup bot** — English BotFather profile and command menu. Run this after merge. It does not register the webhook.
4. **Letterboxd** — the chart job. The worker starts it.
5. **Library history** — `migrate` checks that `CLOUDFLARE_API_TOKEN` can read and write D1, then creates the tables in `db/migrations/`. Run it once before setting `LETTERBOXD_OWNER_IDS`, and again when a new file appears there. It is safe to repeat. `forget` deletes one owner's history; the worker starts it on `/forget yes`.

Layout:

- `worker/` — webhook, Mini App, and wizard, then `workflow_dispatch` of `letterboxd.yml`.
- `worker/public/app/` — Mini App page.
- `vm/letterboxd_genres.js` — wizard steps and date parsing.
- `db/migrations/` — D1 tables for the export comparison, the RSS entries, and the film cache.
- `scripts/` — calendar charts, TMDB charts, the export comparison, the RSS check, the film cache, the animations, and Mini App ZIP and chart files. A chat run sends the charts with `LEBXDBOT_TOKEN`. A Mini App run publishes them for the app.
