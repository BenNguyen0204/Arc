"""Uses a temporary in-memory database and a fake AniList."""
import re
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import anilist
from app.models import ApiCache, db
from tests import app


def media(id, format="TV", english=None, date=(2026, 10, 3), next=None):
    return {
        "id": id, "type": "ANIME", "format": format, "isAdult": False,
        "startDate": dict(zip(("year", "month", "day"), date)),
        "title": {"romaji": f"Romaji {id}", "english": english},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "genres": ["Action", "Comedy", "Drama", "Horror"], "nextAiringEpisode": next, "relations": {"edges": []},
    }


NONE = (None, None, None)
ALL, SOON = "/releases?tab=all", "/releases?tab=all&show=soon"


class ReleasesTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.fetch = self.enterContext(patch("app.anilist._fetch", return_value=[media(1, english="English 1")]))
        self.enterContext(patch("app.anilist._top_retry_at", 0))
        self.client = app.test_client()

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def page(self, path):
        response = self.call("GET", path)
        self.assertEqual(response.status_code, 200)
        return response.text

    def age_cache(self, hours):
        db.session.get(ApiCache, "releases:airing").fetched_at -= timedelta(hours=hours)
        db.session.commit()

    def test_tabs(self):
        def selected(page):
            return page.split('aria-selected="true"')[0].rsplit('value="', 1)[1].split('"')[0]

        self.assertEqual(selected(self.page("/releases")), "all")  # visitors have no library
        self.assertTrue(self.call("GET", "/releases?tab=you").location.startswith("/login"))
        self.call("POST", "/signup", data={"username": "Ana", "password": "correct horse"})
        self.assertEqual(selected(self.page("/releases")), "all")  # the library is still empty
        page = self.page("/releases?tab=you")
        self.assertEqual(selected(page), "you")
        self.assertIn("Add series to your library to see their news here.", page)
        self.call("POST", "/collections", data={"external_id": "1"})
        self.assertEqual(selected(self.page("/releases")), "you")
        for path in ("/releases?tab=nope", "/releases?tab=all&show=nope", "/releases?tab=you&show=airing"):
            self.assertEqual(self.call("GET", path).status_code, 404)

    def test_airing_rows(self):
        now = int(time.time())
        self.fetch.return_value = [
            media(1, english="English 1", next={"episode": 5, "airingAt": now + 3600}),
            media(2, next={"episode": 7, "airingAt": now - 3600}),  # aired since the list was saved
            media(3, "ONA"),
            media(4, "MUSIC"),
        ]
        page = self.page(ALL)
        at = datetime.fromtimestamp(now + 3600, timezone.utc).isoformat()
        for text in ("English 1", "Romaji 2", "Action, Comedy, Drama", "Episode 5 airs", at, "Episode 7 aired",
                     "ONA", "Started 3 Oct 2026", 'aria-pressed="true">Airing this season<', "less than an hour"):
            self.assertIn(text, page)
        for text in ("Drama, Horror", "Romaji 4", "Score"):
            self.assertNotIn(text, page)

    def test_coming_soon_rows(self):
        self.fetch.return_value = [media(1), media(2, "MOVIE", date=(2027, 5, None)), media(3, None, date=NONE)]
        page = self.page(SOON)
        for text in ("Starts 3 Oct 2026", "Starts May 2027", "Date not announced", 'aria-pressed="true">Coming soon<'):
            self.assertIn(text, page)
        self.assertEqual(self.fetch.call_args.kwargs, {"status": "NOT_YET_RELEASED"})

    def test_season_and_limit(self):
        self.fetch.return_value = [media(id) for id in range(1, 41)]
        for month, season in ((1, "WINTER"), (3, "WINTER"), (4, "SPRING"), (9, "SUMMER"), (12, "FALL")):
            with patch("app.anilist.datetime") as clock:
                clock.now.return_value = datetime(2026, month, 28, tzinfo=timezone.utc)
                self.assertEqual(len(anilist._load_airing()), 30)
            self.assertEqual(self.fetch.call_args.kwargs, {"status": "RELEASING", "season": season, "year": 2026})

    def test_owned_titles_are_marked(self):
        self.call("POST", "/signup", data={"username": "Ana", "password": "correct horse"})
        self.assertIn("Add English 1 to library", self.page(ALL))
        self.call("POST", "/collections", data={"external_id": "1"})
        page = self.page(ALL)
        self.assertIn("In your library", page)
        self.assertNotIn("Add English 1 to library", page)

    def test_ticks_on_all_releases(self):
        self.fetch.return_value = [media(1), media(2), media(3)]
        page = self.page(ALL)
        for text in ('class="tick"', "Mark all as seen", 'class="badge"', "releases.js"):
            self.assertNotIn(text, page)  # visitors
        self.call("POST", "/signup", data={"username": "Ana", "password": "correct horse"})

        def see(**data):
            return self.call("POST", "/releases/seen", data={"tab": "all", "show": "airing"} | data)

        def order(path=ALL):
            return re.findall(r'aria-label="Seen, Romaji (\d)"[^>]*aria-pressed="(true|false)"', self.page(path))

        self.assertEqual(see(id="1").text, "0")  # never counts in the badge
        self.assertEqual(order(), [("2", "false"), ("3", "false"), ("1", "true")])
        self.assertNotIn(("1", "true"), order(SOON))  # it is news again in the other list
        see(id="1", seen="0")
        self.assertEqual(order(), [("1", "false"), ("2", "false"), ("3", "false")])
        see()
        self.assertEqual({seen for _, seen in order()}, {"true"})
        self.assertEqual(see(id="99").status_code, 404)
        self.assertEqual(see(show="nope").status_code, 400)

    def test_cache_lasts_6_hours(self):
        self.page(ALL)
        self.age_cache(5)
        self.assertIn("Updated 5 hours ago", self.page(ALL))
        self.assertEqual(self.fetch.call_count, 1)
        self.page(SOON)  # saved separately
        self.assertEqual(self.fetch.call_count, 2)
        self.age_cache(2)
        self.assertIn("less than an hour", self.page(ALL))
        self.assertEqual(self.fetch.call_count, 3)

    def test_failure_shows_saved_list_or_message(self):
        self.page(ALL)
        self.age_cache(7)
        self.fetch.side_effect = anilist.AniListError
        page = self.page(ALL)
        for text in ("English 1", "Updated 7 hours ago", "last saved copy"):
            self.assertIn(text, page)
        self.assertIn("load the list right now", self.page(SOON))

    def test_empty_or_odd_data_never_crashes(self):
        for result in ([], [{}]):
            with patch("app.anilist._fetch", return_value=result), patch("app.anilist._top_retry_at", 0):
                self.assertIn("load the list right now", self.page(ALL))
        self.assertEqual(ApiCache.query.count(), 0)
