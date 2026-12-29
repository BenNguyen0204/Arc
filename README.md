# Arc

A web app for tracking anime, manga and light novels, grouped by series, with your own ratings, reading progress and notes. Films, TV and books come later.

**Status:** early development. You can browse the top 50 anime, overall or by genre, and what is airing or coming soon, without an account, or sign up, search AniList, add series to your library, sort and search it, rate each entry, set its status, track progress, write notes, remove with undo, get recommendations by genre, see news about your series (new seasons, next episodes, new chapters), and see your stats on your profile.

The full plan is in [docs/arcrequirements.md](docs/arcrequirements.md).

## Stack

Flask, PostgreSQL (SQLAlchemy), Jinja templates, plain CSS and JS.

## Project structure

```
app/                 the web app
  __init__.py        setup, and which pages need login
  routes.py          the pages
  models.py          the database tables
  anilist.py         AniList search and top lists, with caching
  mangadex.py        chapter counts for ongoing manga
  stats.py           counts the numbers on the Profile page
  news.py            finds news every hour, and picks what each user sees
  templates/         HTML (names starting with _ are shared pieces)
  static/            CSS and JS
tests/               automatic tests
docs/                requirements and design
create_tables.py     creates missing database tables and columns; run it again after an update
backfill_genres.py   saves genres for entries added before genres were stored
check_news.py        looks for news now, instead of waiting for the hourly check
update_released.py   refreshes totals and release status from AniList
fix_series.py        suggests better series names and merges, and applies them if you say yes
```

## Run it locally

You need Python (built with 3.14) and a PostgreSQL database. These commands are for Windows PowerShell.

```powershell
git clone https://github.com/BenNguyen0204/Arc.git
cd Arc
py -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `.env`:

- `DATABASE_URL`: your PostgreSQL connection string
- `SECRET_KEY`: a random value from `venv\Scripts\python -c "import secrets; print(secrets.token_hex(32))"`

Then create the tables and start the app:

```powershell
venv\Scripts\python create_tables.py
venv\Scripts\python -m flask run --debug
```

Open http://127.0.0.1:5000. Browsing Discover needs no account; sign up to keep a library.

## Tests

```powershell
venv\Scripts\python -m unittest discover -s tests -t .
```

The tests use a temporary in-memory database, not the one in `.env`. Use the full command: the tests delete all tables, so they refuse to start on any other database.

## News

While the app runs, it looks for news when the first page is opened and then every hour. To do it by hand:

```powershell
venv\Scripts\python check_news.py
```

Set `NEWS_JOB=off` in `.env` to turn off the hourly check.

## Deployment

Not deployed yet. The plan is Render's free tier, where the app sleeps when idle, so the first visit after a quiet spell will be slow.

## Use of AI

The code so far was written by Claude Code, an AI coding tool, working from the requirements and design in `docs/`.
