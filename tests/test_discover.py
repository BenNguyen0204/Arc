"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from unittest.mock import patch

from app import series
from app.models import db
from tests import app

MEDIA = [
    {
        "id": id, "type": "ANIME", "format": format, "isAdult": False, "startDate": {"year": 2020},
        "title": {"romaji": f"Romaji {id}", "english": english},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "averageScore": score, "popularity": 60000, "genres": genres, "relations": {"edges": []},
    }
    for id, format, english, score, genres in [
        (1, "TV", "English 1", 90, ["Action"]), (2, "MOVIE", None, 86, ["Action", "Comedy", "Drama", "Horror"])
    ]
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
        self.enterContext(patch("app.anilist._fetch", return_value=MEDIA))
        self.enterContext(patch("app.anilist._top_retry_at", 0))
        with app.app_context():
            series.refresh()
        self.client = app.test_client()

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def test_visitor_sees_list_but_must_log_in_to_add(self):
        page = self.call("GET", "/")
        self.assertEqual(page.status_code, 200)
        for text in ("English 1", "Romaji 2", "9.0", "8.6", "8.6 · 1 part", "Action, Comedy, Drama", "less than an hour"):
            self.assertIn(text, page.text)
        self.assertNotIn("Drama, Horror", page.text)  # at most three genres per row
        response = self.call("POST", "/collections", data={"external_id": "1"})
        self.assertTrue(response.location.startswith("/login"))
        self.assertIn("Log in first", self.call("GET", response.location).text)

    def test_owned_titles_are_marked(self):
        self.call("POST", "/signup",
                  data={"username": "Ana", "password": "correct horse"})
        self.assertNotIn("In library", self.call("GET", "/").text)
        self.call("POST", "/collections", data={"external_id": "1"})
        page = self.call("GET", "/").text
        self.assertEqual(page.count("In library"), 1)
        self.assertNotIn("Add English 1 to library", page)
        self.assertIn("Add Romaji 2 to library", page)

    def test_adding_returns_to_the_same_choices(self):
        self.call("POST", "/signup", data={"username": "Ana", "password": "correct horse"})
        page = self.call("GET", "/?genre=Action&hide=1&sort=newest").text
        self.assertIn('name="back" value="genre=Action&amp;hide=1&amp;sort=newest"', page)
        self.assertEqual(page.count('name="sort" value="newest"'), 2)  # the genre and Hide my series buttons keep it
        for back in ("genre=Action&hide=1&sort=newest", "genre=Slice+of+Life", "", "//evil.example"):
            for _ in range(2):  # the second time it is already in the library
                checklist = self.call("POST", "/collections", data={"external_id": "1", "back": back}).location
                self.assertEqual(self.call("POST", checklist).location, f"/?{back}" if back else "/")
        checklist = self.call("POST", "/collections", data={"external_id": "1"}).location
        self.assertEqual(self.call("POST", checklist).location, "/library")

    def test_genre_filter(self):
        self.assertIn('aria-pressed="true">All<', self.call("GET", "/").text)
        page = self.call("GET", "/?genre=Horror").text
        self.assertIn('aria-pressed="true">Horror<', page)
        self.assertEqual(page.count('aria-pressed="true"'), 1)
        self.assertIn("Romaji 2", page)
        self.assertNotIn("English 1", page)
        self.assertEqual(self.call("GET", "/?genre=Nope").status_code, 404)

    def test_unknown_tab(self):
        self.assertEqual(self.call("GET", "/?tab=nope").status_code, 404)
