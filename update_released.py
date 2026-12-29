"""Refresh the total (episodes, chapters or volumes) and release status of AniList entries. Safe to run again."""
from app import app
from app.news import update

if __name__ == "__main__":
    with app.app_context():
        print("Refreshed %d of %d entries" % update())
