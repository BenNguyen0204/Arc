# Arc

A web app for tracking anime, manga and light novels, grouped by series, with your own ratings, reading progress and notes. Films, TV and books come later.

**Status:** early development. You can browse the top 50 anime, overall or by genre, without an account, or sign up, search AniList and add series to your library. Ratings, reading progress, notes, the Releases feed and Profile stats are not built yet.

The full plan is in [docs/Arc requirements.md](docs/Arc%20requirements.md).

## Stack

Flask, PostgreSQL (SQLAlchemy), Jinja templates, plain CSS and JS.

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
venv\Scripts\flask run --debug
```

Open http://127.0.0.1:5000. Browsing Discover needs no account; sign up to keep a library.

## Tests

```powershell
venv\Scripts\python -m unittest
```

The tests use a temporary in-memory database, not the one in `.env`.

## Deployment

Not deployed yet. The plan is Render's free tier, where the app sleeps when idle, so the first visit after a quiet spell will be slow.

## Use of AI

The code so far was written by Claude Code, an AI coding tool, working from the requirements and design in `docs/`.
