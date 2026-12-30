"""Points the app at a temporary in-memory database, and refuses to run on any other.

The tests delete every table, so they must never reach the real database.
Run with: python -m unittest discover -s tests -t .
"""
import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test"
os.environ["NEWS_JOB"] = "off"

from app import app, series  # noqa: E402

# No threads: they would share the single database connection. test_fill.py runs the job itself.
series.run_in_background = lambda job, *args: None

# If something imported the app before this file, it has already read the real .env.
if app.config["SQLALCHEMY_DATABASE_URI"] != "sqlite://":
    raise RuntimeError("Tests stopped: not on the temporary database. "
                       "Run: python -m unittest discover -s tests -t .")
