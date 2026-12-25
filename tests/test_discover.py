"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from app import anilist
from app.models import ApiCache, db
from tests import app

MEDIA = [
    {
        "id": id, "type": "ANIME", "format": format, "isAdult": False, "startDate": {"year": 2020},
        "title": {"romaji": f"Romaji {id}", "english": english},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "averageScore": score, "genres": ["Action", "Comedy", "Drama", "Horror"], "relations": {"edges": []},
    }
    for id, format, english, score in [(1, "TV", "English 1", 90), (2, "MOVIE", None, 86)]
]


class DiscoverTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.enterContext(patch("app.anilist._request", return_value={"GenreCollection": ["Action", "Horror"]}))
        self.fetch = self.enterContext(patch("app.anilist._fetch", return_value=MEDIA))
        self.enterContext(patch("app.anilist._top_retry_at", 0))
        self.client = app.test_client()

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def age_cache(self, hours):
        db.session.get(ApiCache, "top:anime").fetched_at -= timedelta(hours=hours)
        db.session.commit()

    def test_visitor_sees_list_but_must_log_in_to_add(self):
        page = self.call("GET", "/")
        self.assertEqual(page.status_code, 200)
        for text in ("English 1", "Romaji 2", "9.0", "8.6", "2020 · Movie", "Action, Comedy, Drama", "less than an hour"):
            self.assertIn(text, page.text)
        self.assertNotIn("Drama, Horror", page.text)  # at most three genres per row
        response = self.call("POST", "/collections", data={"external_id": "1"})
        self.assertTrue(response.location.startswith("/login"))
        self.assertIn("Log in first", self.call("GET", response.location).text)

    def test_owned_titles_are_marked(self):
        self.call("POST", "/signup",
                  data={"username": "Ana", "password": "correct horse"})
        self.assertNotIn("In your library", self.call("GET", "/").text)
        self.call("POST", "/collections", data={"external_id": "1"})
        page = self.call("GET", "/").text
        self.assertEqual(page.count("In your library"), 1)
        self.assertNotIn("Add English 1 to library", page)
        self.assertIn("Add Romaji 2 to library", page)

    def test_cache_lasts_12_hours(self):
        self.call("GET", "/")
        self.age_cache(11)
        self.assertIn("Updated 11 hours ago", self.call("GET", "/").text)
        self.assertEqual(self.fetch.call_count, 1)
        self.age_cache(2)
        self.assertIn("less than an hour", self.call("GET", "/").text)
        self.assertEqual(self.fetch.call_count, 2)

    def test_failure_shows_saved_list(self):
        self.call("GET", "/")
        self.age_cache(13)
        self.fetch.side_effect = anilist.AniListError
        for _ in range(2):
            page = self.call("GET", "/")
            self.assertEqual(page.status_code, 200)
            for text in ("English 1", "Updated 13 hours ago", "last saved copy"):
                self.assertIn(text, page.text)
        self.assertEqual(self.fetch.call_count, 2)  # the second visit didn't retry straight away

    def test_failure_or_odd_data_without_saved_list(self):
        for result in ({"side_effect": anilist.AniListError}, {"return_value": []}, {"return_value": [{}]}):
            with patch("app.anilist._fetch", **result), patch("app.anilist._top_retry_at", 0):
                page = self.call("GET", "/")
                self.assertEqual(page.status_code, 200)
                self.assertIn("load the list right now", page.text)
        self.assertEqual([row.key for row in ApiCache.query], ["genres:anime"])

    def test_genre_filter(self):
        self.assertIn('aria-pressed="true">All<', self.call("GET", "/").text)
        self.fetch.return_value = MEDIA[1:]
        page = self.call("GET", "/?genre=Horror").text
        self.assertEqual(self.fetch.call_args.kwargs["genres"], ["Horror"])
        self.assertIn('aria-pressed="true">Horror<', page)
        self.assertEqual(page.count('aria-pressed="true"'), 1)
        self.assertIn("Romaji 2", page)
        self.assertNotIn("English 1", page)
        self.assertIn("English 1", self.call("GET", "/").text)  # "All" is saved separately
        self.assertEqual(self.call("GET", "/?genre=Nope").status_code, 404)

    def test_unknown_tab(self):
        self.assertEqual(self.call("GET", "/?tab=nope").status_code, 404)
