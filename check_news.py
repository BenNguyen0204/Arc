"""Look for news about the titles in every library, as the app does each hour. Safe to run again."""
from app import anilist, app
from app.news import check

if __name__ == "__main__":
    with app.app_context():
        try:
            print("New posts:", check())
        except anilist.AniListError:
            raise SystemExit("AniList isn't answering right now. Try again in a minute.")
