"""Uses a temporary in-memory database, never the real one."""
import re
import unittest
from datetime import datetime, timedelta, timezone

from app.models import Collection, Entry, User, db
from tests import app


class LibraryTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")
        # Oldest first. Each entry is (type, rating).
        self.dune = self.own("Dune", ("book", 8), ("movie", 9), ("movie", 9), category="western")
        self.apothecary = self.own("The Apothecary Diaries", ("novel", None), ("anime", 10), ("anime", None))
        self.berserk = self.own("berserk", ("manga", None))
        self.own("Bob's series", ("anime", 10), name="bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call(client, "POST", "/signup", data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def own(self, title, *entries, name="ana", category="anime"):
        user = User.query.filter_by(username=name).one()
        created_at = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=Collection.query.count())
        collection = Collection(user_id=user.id, name=title, category=category, created_at=created_at)
        db.session.add(collection)
        db.session.flush()
        for type, rating in entries:
            db.session.add(Entry(collection_id=collection.id, source="anilist", external_id="1", type=type,
                                 title=f"{title} {type}", status="Completed", rating=rating,
                                 cover_url=f"https://img/{title}-{type}.jpg"))
        db.session.commit()
        return collection.id

    def names(self, query=""):
        return re.findall('data-name="(.*?)"', self.call(self.ana, "GET", f"/library{query}").text)

    def test_rows(self):
        page = self.call(self.ana, "GET", "/library").text
        for text in ("Score 8.7 out of 10", "Score 10.0 out of 10", "Not rated yet", "3 of 3 entries rated",
                     "1 of 3 entries rated", "0 of 1 entry rated", "Films, Books", "Anime, Light novel"):
            self.assertIn(text, page)
        self.assertNotIn("Bob", page)
        self.assertNotIn("<mark>", page)

    def test_sorts(self):
        dune, apothecary, berserk = "Dune", "The Apothecary Diaries", "berserk"
        for query, expected in (
            ("", [apothecary, dune, berserk]),
            ("?sort=name", [apothecary, berserk, dune]),
            ("?sort=entries", [apothecary, dune, berserk]),
            ("?sort=recent", [berserk, apothecary, dune]),
        ):
            self.assertEqual(self.names(query), expected, query)
        self.assertEqual(self.call(self.ana, "GET", "/library?sort=nope").status_code, 404)

    def test_tabs(self):
        self.assertEqual(self.names("?tab=western"), ["Dune"])
        self.assertEqual(self.names("?tab=anime"), ["The Apothecary Diaries", "berserk"])
        page = self.call(self.ana, "GET", "/library?tab=western").text
        for text in ("All <small>3<", "Anime &amp; manga <small>2<", "Films &amp; books <small>1<"):
            self.assertIn(text, page)
        self.assertEqual(self.call(self.ana, "GET", "/library?tab=nope").status_code, 404)

    def test_deleted_entries_and_series_do_not_count(self):
        Entry.query.filter_by(collection_id=self.dune, type="book").one().deleted_at = db.func.now()
        db.session.get(Collection, self.berserk).deleted_at = db.func.now()
        db.session.commit()
        page = self.call(self.ana, "GET", "/library?tab=western").text
        for text in ("Score 9.0 out of 10", "2 of 2 entries rated", "<small>Films</small>", "All <small>2<"):
            self.assertIn(text, page)
        self.assertEqual(self.call(self.ana, "GET", f"/collections/{self.berserk}").status_code, 404)

    def test_series_page(self):
        path = f"/collections/{self.apothecary}"
        self.assertIn(f'href="{path}"', self.call(self.ana, "GET", "/library").text)
        page = self.call(self.ana, "GET", path).text
        for text in ("Average of 1 rated of 3 entries", "Score 10.0 out of 10", "The Apothecary Diaries novel"):
            self.assertIn(text, page)
        # Grouped in the fixed order, though the light novel was added first; each entry has its own poster.
        self.assertEqual(re.findall('<h2 class="kind (.*?)">', page), ["anime", "novel"])
        self.assertEqual(re.findall(r'https://img/.*-(\w+)\.jpg', page), ["anime", "anime", "novel"])
        self.assertEqual(self.call(self.bob, "GET", path).status_code, 404)
