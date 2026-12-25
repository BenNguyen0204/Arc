"""Run with: python -m unittest. Uses a temporary in-memory database and a fake AniList."""
import os
import unittest
from datetime import timedelta
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test"

import anilist
from app import app
from models import ApiCache, db


def media(id, *genres):
    return {
        "id": id, "type": "ANIME", "format": "TV", "startDate": {"year": 2020},
        "title": {"romaji": f"Title {id}", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "averageScore": 86, "genres": list(genres), "relations": {"edges": []},
    }


MEDIA = [media(1, "Action"), media(2, "Fantasy")]


def fake_request(query, genres=None, ids=None):
    if "GenreCollection" in query:
        return {"GenreCollection": ["Action", "Fantasy", "Hentai", "Slice of Life"]}
    found = [m for m in MEDIA if (not genres or genres[0] in m["genres"]) and (not ids or m["id"] in ids)]
    return {"Page": {"media": found}}


class TopTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.request = self.enterContext(patch("anilist._request", side_effect=fake_request))
        self.enterContext(patch("anilist._top_retry_at", 0))
        self.client = app.test_client()

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def age_cache(self, hours):
        for row in ApiCache.query:
            row.fetched_at -= timedelta(hours=hours)
        db.session.commit()

    def test_visitor_can_filter_by_genre(self):
        page = self.call("GET", "/top").text
        for text in ("Title 1", "Title 2", "8.6", 'aria-pressed="true">All<', ">Slice of Life<"):
            self.assertIn(text, page)
        self.assertNotIn("Hentai", page)

        page = self.call("GET", "/top?genre=Fantasy").text
        self.assertIn("Title 2", page)
        self.assertNotIn("Title 1", page)
        self.assertIn('aria-pressed="true">Fantasy<', page)
        self.assertEqual(page.count('aria-pressed="true"'), 1)

        self.assertIn("No titles here yet", self.call("GET", "/top?genre=Slice+of+Life").text)
        response = self.call("POST", "/collections", data={"external_id": "1"})
        self.assertTrue(response.location.startswith("/login"))

    def test_owned_titles_are_marked(self):
        self.call("POST", "/signup",
                  data={"display_name": "Ana", "email": "ana@example.com", "password": "correct horse"})
        self.call("POST", "/collections", data={"external_id": "2"})
        self.assertEqual(self.call("GET", "/top").text.count("In your library"), 1)

    def test_made_up_genre_is_rejected_and_not_saved(self):
        self.assertEqual(self.call("GET", "/top?genre=Nope").status_code, 404)
        self.assertEqual([row.key for row in ApiCache.query], ["genres:anime"])

    def test_each_genre_is_cached_for_12_hours(self):
        for _ in range(2):
            self.call("GET", "/top")
            self.call("GET", "/top?genre=Fantasy")
        self.assertEqual(self.request.call_count, 3)  # genres, all, Fantasy
        self.age_cache(13)
        self.call("GET", "/top?genre=Fantasy")
        self.assertEqual(self.request.call_count, 5)

    def test_failure_shows_saved_list(self):
        self.call("GET", "/top?genre=Fantasy")
        self.age_cache(13)
        self.request.side_effect = anilist.AniListError
        page = self.call("GET", "/top?genre=Fantasy")
        self.assertEqual(page.status_code, 200)
        for text in ("Title 2", ">Action<", "Updated 13 hours ago", "last saved copy"):
            self.assertIn(text, page.text)
        page = self.call("GET", "/top?genre=Action")  # never saved
        self.assertEqual(page.status_code, 200)
        self.assertIn("load the list right now", page.text)

    def test_failure_with_nothing_saved(self):
        self.request.side_effect = anilist.AniListError
        for path in ("/top", "/top?genre=Fantasy"):
            page = self.call("GET", path)
            self.assertEqual(page.status_code, 200)
            self.assertIn("load the genres right now", page.text)
        self.assertEqual(ApiCache.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
