"""Uses a temporary in-memory database, never the real one."""
import io
import re
import unittest

from app.models import Collection, Entry, EntryGenre, User, db
from tests import app


class ProfileTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call(client, "POST", "/signup", data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def page(self, client=None):
        """The main part of the page as plain text, so other panels can't match by accident."""
        html = self.call(client or self.ana, "GET", "/profile").text
        self.chart = re.search(r'class="bars" role="group" aria-label="(.*?)"', html)
        main = re.search("<main>(.*)</main>", html, re.S)[1]
        return re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", main))

    def own(self, title, *entries, name="ana", removed=False):
        """Each entry is (type, rating, status, progress), plus True if it was removed."""
        user = User.query.filter_by(username=name).one()
        collection = Collection(user_id=user.id, name=title, category="anime",
                                deleted_at=db.func.now() if removed else None)
        db.session.add(collection)
        db.session.flush()
        for type, rating, status, progress, *gone in entries:
            db.session.add(Entry(
                collection_id=collection.id, source="anilist", external_id="1", type=type, title=title, rating=rating,
                status=status, progress=progress, deleted_at=db.func.now() if gone else None,
                genres=[EntryGenre(genre="Drama")],
            ))
        db.session.commit()
        return collection.id

    def test_empty_library(self):
        page = self.page()
        for text in ("0 series", "0 entries logged", "0 finished", "No bio yet.", "Rate an entry", "0 manga chapters read"):
            self.assertIn(text, page)
        self.assertIsNone(self.chart)

    def test_stats_skip_removed_rows_and_other_people(self):
        self.own("Frieren", ("anime", 10, "Completed", 28), ("manga", 9, "Reading", 136),
                 ("manga", 1, "Completed", 500, True))
        self.own("Berserk", ("manga", None, "Plan to read", 5), ("novel", 9, "Completed", 3))
        self.own("Empty")
        self.own("Removed", ("book", 10, "Completed", 0), removed=True)
        self.own("Bob's", ("tv", 10, "Completed", 1), name="bob")
        page = self.page()
        for text in ("3 series", "4 entries logged", "2 finished", "out of 3 rated. Your average is 9.3.",
                     "4 entries across 3 series, 141 manga chapters read.", "Anime 1", "Manga 2", "Light novel 1",
                     "Your favourite genre: Drama (avg 9.3 over 3 rated entries)"):
            self.assertIn(text, page)
        for text in ("Books", "TV series", "Removed", "Bob"):
            self.assertNotIn(text, page)
        self.assertEqual(self.chart[1], "Score 1: 0, Score 2: 0, Score 3: 0, Score 4: 0, Score 5: 0, Score 6: 0, "
                                        "Score 7: 0, Score 8: 0, Score 9: 2, Score 10: 1")

    def test_charts_open_the_library(self):
        self.own("Frieren", ("anime", 10, "Completed", 28), ("anime", 10, "Completed", 5), ("manga", 9, "Reading", 1))
        self.own("Your Name", ("movie", 10, "Completed", 1))
        self.own("Gone", ("movie", 10, "Completed", 1), removed=True)
        self.own("Bob's", ("movie", 10, "Completed", 1), name="bob")
        html = self.call(self.ana, "GET", "/profile").text
        self.assertIn('data-tip="3 entries rated 10 — click to see them"', html)
        self.assertIn('data-tip="1 entry rated 9 — click to see it"', html)
        self.assertNotIn("rating=8", html)  # nothing to open
        self.assertEqual(html.count('href="/library?type=film"'), 2)  # the bar and the legend
        for query, count in re.findall(r'href="/library\?(rating=\d+)" aria-label="(\d+) ', html):
            library = self.call(self.ana, "GET", f"/library?{query}").text
            self.assertEqual(re.search(r'id="match-count">(\d+) ', library)[1], count, query)

    def test_top_three(self):
        for title, *ratings in (("Low", 3), ("One nine", 9), ("Two nines", 9, 9), ("Ten", 10), ("Unrated", None)):
            self.own(title, *(("anime", rating, "Completed", 0) for rating in ratings))
        top = self.page().split("Your top three")[1]
        self.assertEqual(re.findall("Ten|Two nines|One nine|Low|Unrated", top), ["Ten", "Two nines", "One nine"])

    def test_changes_show_at_once(self):
        self.own("Frieren", ("anime", 10, "Completed", 28))
        self.assertIn("Your average is 10.0", self.page())
        self.call(self.ana, "POST", f"/entries/{Entry.query.one().id}", data={"rating": "4"})
        self.assertIn("Your average is 4.0", self.page())

    def test_pictures(self):
        jpeg = b"\xff\xd8\xff" + b"x" * 100

        def send(client, kind, data):
            files = {"image": (io.BytesIO(data), "image.jpg")}
            return self.call(client, "POST", f"/profile/{kind}", data=files).status_code

        for kind in ("avatar", "banner"):
            self.assertEqual(self.call(self.ana, "GET", f"/profile/{kind}").status_code, 404)
            self.assertEqual(send(self.ana, kind, jpeg), 204)
            path = re.search(f'src="(/profile/{kind}.*?)"', self.call(self.ana, "GET", "/profile").text)[1]
            response = self.call(self.ana, "GET", path)
            self.assertEqual((response.data, response.mimetype), (jpeg, "image/jpeg"))
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(self.call(self.bob, "GET", path).status_code, 404)  # bob has none, and never sees ana's
            for bad, status in ((b"<svg onload=alert(1)>", 400), (b"", 400), (jpeg + b"x" * 1_100_000, 413)):
                self.assertEqual(send(self.ana, kind, bad), status)
            self.assertEqual(self.call(self.ana, "GET", path).data, jpeg)
        self.assertIn("/profile/avatar?", self.call(self.ana, "GET", "/library").text)  # also in the menu
        self.assertEqual(self.call(self.ana, "POST", "/profile/avatar").status_code, 400)
        self.assertEqual(self.call(self.ana, "POST", "/profile/avatar", data={"remove": "1"}).location, "/profile")
        self.assertEqual(self.call(self.ana, "GET", "/profile/avatar").status_code, 404)
        self.assertEqual(self.call(self.ana, "GET", "/profile/banner").status_code, 200)
        self.assertTrue(self.call(app.test_client(), "GET", "/profile/avatar").location.startswith("/login"))
        self.assertEqual(self.call(app.test_client(), "GET", "/profile/other").status_code, 302)

    def test_bio(self):
        def save(client, bio):
            return self.call(client, "POST", "/profile/bio", data={"bio": bio}).status_code

        self.assertEqual(save(self.ana, "  Anime <b>&\n manga\0 "), 302)
        self.assertIn("Anime &lt;b&gt;&amp; manga", self.page())
        self.assertIn("No bio yet.", self.page(self.bob))
        self.assertEqual(save(self.ana, "x" * 161), 400)
        self.assertIn("Anime", self.page())
        self.assertEqual(save(self.ana, " "), 302)
        self.assertIsNone(User.query.filter_by(username="ana").one().bio)
        self.assertTrue(self.call(app.test_client(), "POST", "/profile/bio").location.startswith("/login"))
