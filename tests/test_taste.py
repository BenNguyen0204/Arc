"""Hiding series and genres, Recommend and the sorts. Uses a temporary in-memory database and no AniList."""
import re
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app import series
from app.models import Collection, Entry, EntryGenre, HiddenSeries, Series, SeriesPart, User, db
from tests import app

# root id, title, score, popularity, genres, started
SERIES = [
    (1, "Alpha", 8.5, 60000, "Action, Drama", "2010-04-01"),
    (2, "Beta", 8.4, 90000, "Comedy", "2024-01-05"),
    (3, "Gamma", 8.3, 70000, "Drama, Ecchi", None),
    (4, "Delta", 8.2, 80000, "Mystery", "2026-10-00"),
]


class TasteTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.enterContext(patch("app.anilist.anime_genres", return_value=["Action", "Comedy", "Drama", "Ecchi", "Mystery"]))
        for id, title, score, popularity, genres, started in SERIES:
            db.session.add(Series(root_id=id, title=title, first_id=str(id), score=score, parts=1, popularity=popularity,
                                  genres=genres, started=started, updated_at=datetime.now(timezone.utc)))
            db.session.flush()
            db.session.add(SeriesPart(external_id=str(id), root_id=id))
        db.session.commit()
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call("POST", "/signup", client, data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, client=None, **kwargs):
        with app.app_context():
            return (client or self.ana).open(path, method=method, **kwargs)

    def titles(self, path, client=None):
        page = self.call("GET", path, client)
        self.assertEqual(page.status_code, 200)
        return re.findall(r"<span>(Alpha|Beta|Gamma|Delta)\n", page.text)

    def rate(self, name, rating, *genres):
        """A series in Ana's library that isn't on Discover."""
        collection = Collection(user_id=User.query.filter_by(username="ana").one().id, name=name, category="anime")
        db.session.add(collection)
        db.session.flush()
        db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(1000 + collection.id), type="anime",
                             title=name, status="Completed", rating=rating, genres=[EntryGenre(genre=g) for g in genres]))
        db.session.commit()

    def test_not_interested_and_undo(self):
        for _ in range(2):  # a double click is harmless
            self.assertEqual(self.call("POST", "/hidden-series/1").status_code, 204)
        for path in ("/", "/recommend"):
            self.assertEqual(self.titles(path), ["Beta", "Gamma", "Delta"], path)
            self.assertIn("Alpha", self.titles(path, self.bob))
        self.assertIsNotNone(HiddenSeries.query.one().hidden_at)
        self.assertIn("Unhide Alpha", self.call("GET", "/profile").text)
        self.call("POST", "/hidden-series/1", self.bob, data={"hide": "0"})  # only his own
        self.assertNotIn("Alpha", self.titles("/"))
        self.assertEqual(self.call("POST", "/hidden-series/1", data={"hide": "0"}).status_code, 204)  # Undo
        for path in ("/", "/recommend"):
            self.assertIn("Alpha", self.titles(path), path)

    def test_unhide_on_profile(self):
        self.call("POST", "/hidden-series/1")
        response = self.call("POST", "/hidden-series/1", data={"hide": "0", "back": "1"})
        self.assertEqual(response.location, "/profile#hidden")
        self.assertNotIn("Unhide", self.call("GET", "/profile").text)

    def test_hidden_series_stays_hidden_when_its_root_changes(self):
        self.call("POST", "/hidden-series/1")
        SeriesPart.query.filter_by(external_id="1").update({"root_id": 2})
        db.session.commit()
        self.assertNotIn("Beta", self.titles("/"))
        self.call("POST", "/hidden-series/2", data={"hide": "0"})
        self.assertIn("Beta", self.titles("/"))

    def test_hiding_needs_login_and_a_real_series(self):
        self.assertTrue(self.call("POST", "/hidden-series/1", app.test_client()).location.startswith("/login"))
        self.assertTrue(self.call("GET", "/recommend", app.test_client()).location.startswith("/login"))
        self.assertEqual(self.call("POST", "/hidden-series/99").status_code, 404)
        self.assertNotIn("Not interested", self.call("GET", "/", app.test_client()).text)

    def test_hidden_genre(self):
        self.assertEqual(self.call("POST", "/hidden-genres", data={"genre": "Drama"}).location, "/profile#genres")
        for path in ("/", "/recommend", "/?genre=Drama"):
            self.assertEqual(self.titles(path), ["Beta", "Delta"], path)
            self.assertNotIn('value="Drama"', self.call("GET", path).text)
        self.assertEqual(len(self.titles("/", self.bob)), 4)
        self.assertRegex(self.call("GET", "/profile").text, 'value="Drama"[^>]*aria-pressed="true"')
        self.assertEqual(self.call("POST", "/hidden-genres", data={"genre": "Nope"}).status_code, 404)
        self.call("POST", "/hidden-genres", data={"genre": "Drama", "hide": "0"})
        self.assertEqual(len(self.titles("/")), 4)

    def test_recommend_learns_from_ratings(self):
        self.rate("Bad one", 2, "Action", "Drama")
        self.rate("Monster", 9, "Mystery")
        self.assertEqual(self.titles("/recommend"), ["Alpha", "Beta", "Gamma", "Delta"])  # two ratings are too few
        self.assertNotIn("Because", self.call("GET", "/recommend").text)
        self.rate("Not rated", None, "Mystery")
        self.assertNotIn("Because", self.call("GET", "/recommend").text)
        self.rate("Fine", 6, "Comedy")  # counts as a rating, moves nothing
        self.assertEqual(self.titles("/recommend"), ["Delta", "Beta", "Alpha", "Gamma"])
        page = self.call("GET", "/recommend").text
        self.assertEqual(page.count("Because you rated Monster 9<"), 1)
        self.assertNotIn("Because you rated Bad", page)
        self.assertEqual(self.titles("/"), ["Alpha", "Beta", "Gamma", "Delta"])  # Discover doesn't change
        self.assertEqual(self.titles("/recommend", self.bob), ["Alpha", "Beta", "Gamma", "Delta"])

    def test_genre_weights(self):
        weights = series._genre_weights([("a", 9, {"X", "Y"}), ("b", 8, {"X"}), ("c", 4.9, {"Y", "Z"}), ("d", 5, {"Z"})])
        self.assertEqual({genre: round(weight, 2) for genre, weight in weights.items()}, {"X": 0.5, "Y": 0, "Z": -0.33})

    def test_sorts(self):
        for sort, order in (("score", ["Alpha", "Beta", "Gamma", "Delta"]), ("popularity", ["Beta", "Delta", "Gamma", "Alpha"]),
                            ("newest", ["Delta", "Beta", "Alpha", "Gamma"])):
            self.assertEqual(self.titles(f"/?sort={sort}"), order)
            self.assertEqual(self.titles("/"), order)  # remembered
            self.assertEqual(self.titles("/", self.bob)[0], "Alpha")
        self.assertEqual(self.titles("/?sort=popularity", app.test_client())[0], "Beta")
        self.assertEqual(self.call("GET", "/?sort=nope").status_code, 404)
