# Arc requirements

Dec 25, 2026 · @Ben

Arc is a web app for tracking anime, manga, light novels, films and books, grouped by series, with your own ratings, reading progress, notes and a feed of new releases.

## Overview

- **Name:** Arc.
- **Who it’s for:** one person tracking what they watch and read, starting with anime, manga and light novels, later films, TV and books.
- **Core idea:** everything is grouped by series. A series such as Mushoku Tensei holds its anime seasons, manga and light novel as separate entries. Each entry is rated on its own, and the series score is the average of the rated entries.
- **Four pages:** Discover (popular anime to add), Releases (a feed of news), Library (your series) and Profile (your stats).
- **Stack:** Flask, PostgreSQL, HTML/CSS/JS, deployed on Render.

## Scope

Build in this order. Version 1 covers anime, manga and light novels; films and books come after.

| Feature | Version | Notes |
| --- | --- | --- |
| Sign up, log in, log out | 1 | Each person has a private library |
| Search AniList and add a series | 1 | Pick which seasons, manga and light novel to add |
| Series with entries (seasons, manga, light novel) | 1 | One series holds many entries |
| Rate each entry 1 to 10 | 1 | Series score = average of rated entries only |
| Status per entry | 1 | Watching, Reading, Completed, Plan to watch/read, Dropped |
| Posters for each series and entry | 1 | From AniList cover images |
| Library search, category tabs and sort | 1 |  |
| Progress for anime, manga and light novels | 1 | Episode, chapter or volume reached, out of the total from AniList; “ongoing” when it is still releasing and AniList has none |
| Notes on each entry | 1 | Free text, saved as you type |
| Safe delete with undo | 1 | See non-functional section |
| Releases feed | 2 | New and upcoming seasons, episodes, chapters, volumes |
| “New” badges and alerts on series with news | 2 | Driven by the feed and by unread chapters |
| Profile page with stats | 2 |  |
| Films, TV and books (TMDB, Open Library) | 3 | Same series model, Films & books tab |
| Weighted scores, import from MyAnimeList | Later |  |

## Grouping into series

- [ ] A series is named after its main title, with that title’s cover. To find it, follow AniList’s PREQUEL, PARENT and SOURCE links upward (at most 6 hops) and take the earliest TV series, manga or light novel. ONE PIECE FAN LETTER goes into One Piece.
- [ ] A film with no PREQUEL or PARENT link also follows ALTERNATIVE to a TV or web series, so the Gurren Lagann films go into Gurren Lagann. A one-episode special does too, if it retells exactly one show, so Steins;Gate 0 goes into Steins;Gate. The same story (sequel, recap, retelling, remake) is one series; other main characters or another story is a separate one. Where AniList’s links get that wrong, a short list in `app/anilist.py` (`BELONGS_TO`) fixes it by hand. Two shows are never joined by ALTERNATIVE, and CHARACTER and OTHER never join anything.
- [ ] Adding a title related to a series you already have puts it in that series instead of making a new one. This is checked first, so the root is only looked up when nothing matches.
- [ ] The Add and Save buttons show “Adding…” or “Saving…” and are disabled while the request runs.
- [ ] Wrong guesses can be fixed by hand on the series page: rename, change poster, move an entry to another series.

## Library

- [ ] Tabs: **All**, **Anime & manga**, **Films & books**, each with a count. Tabs only filter one shared library; they never split the data.
- [ ] A series’ tab comes from its `category` (`anime` or `western`), set from the first entry added and changeable by hand. One series can mix sources, for example One Piece with anime, manga and the Netflix live action.
- [ ] Each row shows a small poster, the score ring, the name, the kinds of entries it holds and how many are rated.
- [ ] The score ring fills in proportion to the series average out of 10.
- [ ] A **New** badge shows when the series has unread news or new chapters past your progress.
- [ ] Search box filters the list by name as you type, from the first letter; names that start with the text come first, then names that contain it; no match shows a message and a Clear search button.
- [ ] Sort: Top rated, A to Z (ignoring a leading “The”), Most entries, Recently added.
- [ ] Genre chips on top, only genres in your library, each with how many series it leaves: “Action 42”. Several can be on, then a series must have all of them. All turns them off. They are in the address (`/library?genre=action,drama`) and work together with the search, sort, tabs and other filters. A series has the genres it has on Discover; one that isn’t there gets them from its own entries by the same rule.
- [ ] `/library?rating=10` and `/library?type=film` show only those entries, under their series. A chip on top says “Rated 10 · 92 entries” and clears the filter. Tabs, search and sort keep it.
- [ ] A “…” menu on each row has “Remove from library”. The row goes away without reloading, with Undo for 5 seconds.
- [ ] Clicking a row opens the series page, with a back button to the library.

## Series page

- [ ] Header: series poster next to a large score ring with the average, plus “average of N rated of M entries”. Unrated entries don’t count.
- [ ] Alert box when there is news (“Season 3 announced”) or unread chapters, with a button to the Releases feed.
- [ ] Entries grouped by type: Anime, TV series, Films, Manga, Light novel, Books.
- [ ] Each entry has its own poster: each anime season or film uses its own cover; manga and light novels use the volume 1 cover.
- [ ] Rating: ten dots, tap dot N to rate N out of 10, tap the same dot again to clear.
- [ ] Status shown under the entry title.
- [ ] Progress: “Watched up to episode X of Y” or “Read up to chapter X of Y out” (or volume), with minus and plus buttons and a number box, never below 0 or above the total. “ongoing” shows only when the total is unknown and AniList says RELEASING or NOT_YET_RELEASED. Films and one-episode specials have a Watched checkbox instead. A badge shows “N new chapters” when you are behind on something you are reading.
- [ ] Reaching the last episode, chapter or volume switches the status to Completed. This doesn’t happen for a manga that is still running, or when the total is unknown.
- [ ] Notes: a text box under every entry, saved as you type.
- [ ] Button to add another season, volume or film to the series.
- [ ] Remove button on each entry, and “Remove series” at the bottom. Removing the last entry asks whether to remove the series too or keep it empty.

## Search suggestions

- [ ] Typing in the global search or the “Add to library” search lists up to 8 matching titles under the box, each with its poster, format (TV, Movie, Manga, Novel) and year. It starts at 2 letters, after a 300 ms pause; a new letter cancels the request before it. Results are reused for 5 minutes in the browser and 1 day on the server. Clicking one shows only that title with its Add button; nothing is added by the click itself. Enter shows all results. Arrow keys move through the list, Enter picks, Esc closes it. No match shows “No results”; an AniList failure or rate limit shows a short error.

## Add to library checklist

- [ ] “Add to library” opens this list in a box over the page. Nothing is added until Save. Esc, a tap outside or the close button closes it. If saving fails, the box stays open with a short error.
- [ ] Saving never reloads the page: the row changes to “In library” (a link to the series) and a message in the corner says “Added One Piece · Undo” for 5 seconds.
- [ ] Ticking a title opens a panel with its status, rating and progress; unticking hides it. Titles already in the library show their current values and can be edited.
- [ ] Choosing Completed fills progress to the total. Progress above 0 on a “Plan to…” title switches it to Watching or Reading.
- [ ] Titles that aren’t out say “Not released yet”, with the air or release date when AniList has one. Manga show how many chapters are out (AniList when finished, MangaDex while ongoing).
- [ ] Unticking a title you own shows “Will be removed when you save”; Save asks before removing.
- [ ] Save sends everything in one request. On the series page’s own list it then shows “Saved”, or “Removed. Undo” if something was removed.
- [ ] Music videos and trailers (AniList format MUSIC) and titles linked only as CHARACTER or OTHER are not listed.

## Discover

- [ ] Shows series, not seasons. Titles are grouped by their main title (see Grouping into series). The name and poster are those of the first show that is out, or the first film if there is no show. Manga, specials, trailers and music videos never give the name.
- [ ] Series score: the plain average of the AniList scores of its TV and movie parts. ONA and TV shorts only count if more than 50,000 AniList users have them. Manga, light novels and parts without a score never count. The row says how many counted: “8.7 · 5 parts”.
- [ ] A series has a genre if at least a tenth of those parts have it, or the one it is named after does. So one film with Music doesn’t make Detective Conan a music series. Music videos are left out of series completely.
- [ ] 50 series, sorted by Score, Popularity or Newest (when the newest part that is out started). Ones you have any part of say “In library”.
- [ ] “Hide my series” (when logged in) shows the 50 best that you have no part of. New seasons of series you have only show in Releases.
- [ ] Genre, sort and “Hide my series” stay on together, and in the address, so Back and reload show the same list. Opening Discover from the menu starts fresh.
- [ ] Discover and Library come back to the same place after Back, a reload, or the arrow on a series page.
- [ ] When a series leaves the list (“Not interested”, or added while “Hide my series” is on), its row closes without a reload, the next best series comes in at the bottom and the ranks are counted again. Undo puts it back in its old place.
- [ ] “Not interested” hides a series, with Undo for 5 seconds. The “Hidden series” button on Profile opens a box that lists them, each with Unhide.
- [ ] The app builds the list in the background, once a day, and on the first visit after the server slept. The page only reads the database.
- [ ] Every genre shows 50 series. “All” has series with more than 50,000 AniList users. Genres with fewer than 100 of those, such as Mecha, also get titles with more than 5,000 users.
- [ ] If a genre still shows fewer than 50, the page shows those right away with “Loading more…” and adds the rest without a reload. If AniList fails, it says “Showing 18 series. More will load later.”

## Releases feed

A timeline of news, newest first, that updates as soon as a new season, episode, chapter or volume is announced or released.

- [ ] Top tabs, kept in the address: **For you** (news about series you have) and **All releases** (works without login, and is where visitors start).
- [ ] All releases has two pills, each the 30 most popular anime from AniList, saved for 6 hours: **Airing this season** (RELEASING, started this calendar quarter) and **Coming soon** (NOT_YET_RELEASED). Each row shows the poster, title, format, up to 3 genres, the next episode in local time or the start date (“Date not announced” if unknown), and “Add to library” or “In your library”. If AniList fails, the saved list stays with a short message.

For you:

- [ ] Needs login. It is the first tab when your library has series; otherwise All releases is. An empty library says “Add series to your library to see their news here.”
- [ ] Each post shows the series poster, series name, kind of news, how long ago, one line of detail and “Open in library”. Newest first, with pills **All**, **Out now** and **Upcoming**.
- [ ] **New season:** AniList lists a sequel that isn’t out yet and that you don’t have.
- [ ] **Next episode:** for anime you are Watching, until your progress reaches that episode.
- [ ] **New chapters** / **New volumes:** for manga and light novels you are Reading, when more is out than your progress: “You’re on chapter 136, 5 new”. Only the newest count is shown, and it goes away when you catch up.
- [ ] Unseen posts have a dot. “Open in library” opens the series and marks the post seen.
- [ ] A tick on each row marks it seen; tap again to undo. Seen rows look faded and move below the others. “Mark all as seen” covers all of For you, or the open list on All releases. It saves without reloading; if that fails, the tick goes back and a short error shows.
- [ ] The number on the Releases menu item is the unseen posts in For you only, “99+” above 99, hidden at 0. Visitors see no ticks and no number.
- [ ] The app checks every title in any library each hour while it runs (`python -m scripts.check_news` does it by hand). AniList answers are reused for up to a day, or until the next episode has aired; MangaDex counts for up to a day. Running it again never adds a post twice.
- [ ] Ongoing manga get their chapter count from MangaDex, which can lag, so progress may go past it. Ongoing light novels have no count.
- [ ] Side panel on every page: **Waiting for you** (unread chapters by series) and **Coming up** (upcoming releases from your library). On narrow screens both are hidden and only the search box stays, at the top.
- [ ] The app checks the APIs on a schedule (for example hourly) and creates feed posts from what changed.

## Profile

- [ ] Banner, avatar, name (the username) and a one-line bio you can edit, up to 160 characters.
- [ ] Profile picture and background from your computer, by clicking the picture itself (only the file box opens) or its button in the Edit profile popup, which also holds the bio. The browser crops them (400×400 and 1280×340) and turns them into JPEG before uploading; at most 1 MB each. They are kept in the database, because Render’s free tier doesn’t keep files. Without one, the initial and the drawn banner show.
- [ ] Headline counts: series, entries logged, entries finished.
- [ ] **How you rate:** a bar chart of how many entries got each score from 1 to 10, plus your overall average. Clicking a bar opens Library with those entries.
- [ ] **What you log:** a bar split by type (Anime, Manga, Light novel, TV, Films, Books) with counts, and total manga chapters read. Clicking a type opens Library with those entries.
- [ ] **Favourite genre**: the best rated one, from at least 3 rated entries.
- [ ] Removed series and entries never count.
- [ ] All stats recalculate when you change a rating or progress.

## Layout and visual design

The approved mockup is the Arc artboard on the [Anime tracker UI canvas](https://claude.ai/artifact/KyUnufemsfN92mXZcDdUnt).

- **Layout:** three columns like a social feed. Left: menu (Discover, Releases, Library, Profile), an “Add to library” button, your name. Middle: the page content. Right: global search, Waiting for you, Coming up. From 1280px wide, the page grows up to 1600px: the sides stay 260px and 340px, and the middle takes the rest, with bigger rows. Over 1800px, Discover shows poster cards, three per row. The side columns stay in view while the page scrolls. On a phone the columns stack, and a top bar holds a three-line button and the logo, with the search box below it. The button slides the menu in from the left.
- **Logo:** the word Arc with a small arc mark ending in a coral dot.
- **Signature element:** the score ring around each average.
- **Colours:** background #FBFAFF, ink #16141F, muted text #615C73, lines #E6E3EE, main accent violet #5B3DF5, news accent coral #FF6B4A.
- **Fonts:** Bricolage Grotesque for headings and scores, Figtree for body text.
- **Rules:** buttons and controls at least 44 px tall, visible keyboard focus, text contrast at least 4.5:1, no emoji as icons.

## Data sources and APIs

Each source sits behind its own search function that returns one shared format (title, type, year, cover, external id), so new sources can be added without changing the pages.

| Source | Used for | Version | To confirm |
| --- | --- | --- | --- |
| AniList GraphQL API | Search anime, manga, light novels; covers (`coverImage`, incl. its colour); related seasons and adaptations (`relations`); airing schedule and upcoming titles | 1 | Rate limits; cache titles and covers in the database instead of calling on every page load |
| MangaDex API (or similar) | Latest chapter numbers for ongoing manga | 1 for the note on the checklist, 2 for the feed | Counts translated chapters, so it can be a few behind Japan |
| MyAnimeList API | Possible import and news | Later | Whether a usable announcements source exists |
| TMDB API | Films and TV, including film collections | 3 | Already used in CineMatch |
| Open Library or Google Books | Books | 3 |  |

## Data model

A user has many collections (series); a collection has many entries; feed posts point at an entry’s external id. The series score is computed with SQL, `AVG(rating) WHERE rating IS NOT NULL`, never stored.

| Table | Main columns |
| --- | --- |
| users | id, username (unique, ignoring capitals), password\_hash, bio, avatar and banner (JPEG files), avatar\_at and banner\_at (upload times), created\_at |
| collections | id, user\_id, name, category (anime / western), cover\_url, cover\_color, created\_at, deleted\_at |
| entries | id, collection\_id, source (anilist / tmdb / books), external\_id, type (anime / manga / novel / movie / tv / book), title, season, cover\_url, status, rating (1 to 10, nullable), progress, progress\_unit (episode / chapter / volume / book), latest\_released (for anime, the total number of episodes; empty if unknown), release\_status (from AniList), note, deleted\_at |
| anilist\_cache | anilist\_id, data (JSON: the title and the ids it links to), fetched\_at. Reused for 1 day if RELEASING or NOT\_YET\_RELEASED, otherwise 7 days. Shared by all users |
| entry\_genres | entry\_id, genre (one row per genre, from AniList) |
| feed\_posts | id, source, external\_id (the title in the library), kind (new season / next episode / new chapters / new volumes), number (episode, chapter or volume; for a new season its AniList id). A ticked title on All releases gets a row too, of kind “list airing” or “list soon”, title, body, release\_at, when (out / upcoming), created\_at. Unique on source, external\_id, kind and number. Shared by all users |
| series | root\_id (AniList id of its first show, or first film), title, cover\_url, first\_id (the same, for “Add to library”), score, parts (how many count), popularity, genres, started, updated\_at. Shared by all users |
| genre\_lists | genre, next\_page (of AniList’s list, empty if there are no more), updated\_at: genres that got less known series. Shared by all users |
| hidden\_series | user\_id, root\_anilist\_id, hidden\_at |
| series\_parts | external\_id, root\_id: which series each AniList title belongs to |
| post\_reads | user\_id, post\_id, read\_at |

## Non-functional

- [ ] **Accounts:** passwords hashed; every route that reads or changes data checks the user is logged in and owns the item.
- [ ] **Secrets:** API keys, database URL and secret key only in environment variables; `.env` in `.gitignore`.
- [ ] **Safe delete:** a confirmation that names the item, the request sends the exact id of the clicked item, the server checks ownership, rows are soft-deleted (`deleted_at`) with Undo for 5 seconds, and the list reloads from the server after every create and delete.
- [ ] **Backups:** automatic database backups or a weekly export.
- [ ] **Accessibility:** real buttons and inputs, labels on icon buttons and text fields, 44 px touch targets, 4.5:1 text contrast, works at phone width.
- [ ] **Deployment:** Render with gunicorn, set up in `render.yaml`, `debug` off. The hourly news check only runs while the free app is awake.
- [ ] **Honesty in the repo:** README says AI helped build it and what was done by hand.

## Open questions

- Which source gives reliable chapter counts for ongoing manga and light novel volumes?
- How often should the feed check for news, and should it ever notify outside the app (email, push)?
- Is the library private only, or can the profile be shared with a public link?
- Final name check: is “Arc” free to use as a repo and site name?
