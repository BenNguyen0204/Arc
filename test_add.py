"""Run with: python -m unittest. Uses a temporary in-memory database and a fake AniList."""
import os
import unittest
from datetime import timedelta
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test"

import anilist
from app import app
from models import ApiCache, Collection, Entry, db


def media(id, type, format, links=()):
    return {
        "id": id, "type": type, "format": format, "isAdult": False, "startDate": {"year": 2000 + id},
        "title": {"romaji": f"Title {id}", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "relations": {"edges": [{"relationType": kind, "node": {"id": to}} for kind, to in links]},
    }


# Season 1 -> season 2 -> season 3, so season 3 is only found by following links.
MEDIA = {
    1: media(1, "ANIME", "TV", [("SEQUEL", 2), ("SOURCE", 4), ("SPIN_OFF", 5)]),
    2: media(2, "ANIME", "TV", [("PREQUEL", 1), ("SEQUEL", 3)]),
    3: media(3, "ANIME", "MOVIE", [("PREQUEL", 2)]),
    4: media(4, "MANGA", "NOVEL", [("ADAPTATION", 1)]),
    5: media(5, "MANGA", "MANGA"),
}


def fake_fetch(query, search=None, ids=None):
    return [MEDIA[i] for i in ids if i in MEDIA] if ids else list(MEDIA.values())


class AddTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        patcher = patch("anilist._fetch", side_effect=fake_fetch)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call(client, "POST", "/signup",
                  data={"display_name": name, "email": f"{name}@example.com", "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def add(self, client, external_id):
        return self.call(client, "POST", "/collections", data={"external_id": external_id})

    def test_search_is_cached(self):
        for q in ("Title", " title "):
            self.assertIn("Title 4", self.call(self.ana, "GET", "/add", query_string={"q": q}).text)
        self.assertEqual(self.fetch.call_count, 1)

    def test_old_cache_is_refreshed_or_used_when_anilist_is_down(self):
        anilist.search("title")
        row = db.session.get(ApiCache, "search:title")
        row.fetched_at -= timedelta(days=2)
        db.session.commit()
        self.fetch.side_effect = anilist.AniListError
        self.assertEqual(len(anilist.search("title")), 5)
        self.fetch.side_effect = fake_fetch
        anilist.search("title")
        self.assertEqual(self.fetch.call_count, 3)

    def test_add_series_and_pick_entries(self):
        path = self.add(self.ana, 1).location
        page = self.call(self.ana, "GET", path).text
        for title in ("Title 2", "Title 3", "Title 4"):
            self.assertIn(title, page)
        self.assertNotIn("Title 5", page)

        # 1 is already saved and 99 isn't in the series: neither may be added.
        picks = {"external_id": ["1", "3", "4", "99"]}
        self.assertEqual(self.call(self.ana, "POST", path, data=picks).location, "/library")
        self.call(self.ana, "POST", path, data=picks)
        saved = [(e.external_id, e.type, e.title, e.cover_url) for e in Entry.query.order_by(Entry.id)]
        self.assertEqual(saved, [
            ("1", "anime", "Title 1", "https://img/1.jpg"),
            ("3", "movie", "Title 3", "https://img/3.jpg"),
            ("4", "novel", "Title 4", "https://img/4.jpg"),
        ])
        self.assertIn("3 entries", self.call(self.ana, "GET", "/library").text)

    def test_adding_twice_opens_the_same_series(self):
        self.assertEqual(self.add(self.ana, 1).location, self.add(self.ana, 1).location)
        self.assertEqual(Collection.query.count(), 1)

    def test_libraries_are_private(self):
        path = self.add(self.ana, 1).location
        self.assertEqual(self.call(self.bob, "GET", path).status_code, 404)
        self.assertEqual(self.call(self.bob, "POST", path, data={"external_id": "2"}).status_code, 404)
        self.assertNotIn("Title 1", self.call(self.bob, "GET", "/library").text)
        self.assertNotEqual(self.add(self.bob, 1).location, path)
        self.assertEqual(Entry.query.count(), 2)

    def test_errors_add_nothing(self):
        self.assertEqual(self.add(self.ana, "abc").status_code, 400)
        self.assertEqual(self.add(self.ana, 99).status_code, 404)
        self.fetch.side_effect = anilist.AniListError
        self.assertEqual(self.add(self.ana, 1).status_code, 502)
        self.assertEqual(self.call(self.ana, "GET", "/add?q=new").status_code, 502)
        self.assertEqual(Collection.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
