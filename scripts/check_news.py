"""Look for news and refresh the list on Discover, as the app does each hour. Safe to run again."""
from app import anilist, app, series
from app.news import check

if __name__ == "__main__":
    with app.app_context():
        try:
            print("New posts:", check())
            print("Discover list refreshed:", series.refresh_if_old())  # once a day, takes minutes
        except anilist.AniListError:
            raise SystemExit("AniList isn't answering right now. Try again in a minute.")
