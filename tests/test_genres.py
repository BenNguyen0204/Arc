"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from unittest.mock import patch

from app import series
from app.models import Collection, Entry, EntryGenre, User, db
from tests import app

from scripts.backfill_genres import backfill


def media(id, *genres):
    return {
        "id": id, "type": "ANIME", "format": "TV", "startDate": {"year": 2020},
        "title": {"romaji": f"Title {id}.", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "averageScore": 86, "popularity": 90000 - id, "genres": list(genres), "relations": {"edges": []},
    }


# 60 Fantasy titles with the same score, so the best known come first: 1, 2, 3... They take two pages. 1 to 3 are also Drama.
MEDIA = [media(i, "Fantasy", *(["Drama"] if i <= 3 else [])) for i in range(1, 61)] + [media(99, "Action")]


def fake_request(query, genres=None, ids=None, page=1, popularity=None):
    if "GenreCollection" in query:
        return {"GenreCollection": ["Action", "Drama", "Fantasy", "Hentai", "Slice of Life"]}
    found = [m for m in MEDIA if (not genres or genres[0] in m["genres"]) and (not ids or m["id"] in ids)]
    return {"Page": {"media": found[(page - 1) * 50:page * 50]}}


class GenresTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.request = self.enterContext(patch("app.anilist._request", side_effect=fake_request))
        self.enterContext(patch("app.anilist._top_retry_at", 0))
        with app.app_context():
            series.refresh()
        self.client = self.sign_up("ana")

    def sign_up(self, name):
        client = app.test_client()
        self.call("POST", "/signup", client,
                  data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, client=None, **kwargs):
        with app.app_context():
            return (client or self.client).open(path, method=method, **kwargs)

    def own(self, *entries, name="ana"):
        """Each entry is (external id, rating, genres)."""
        user = User.query.filter_by(username=name).one()
        collection = Collection(user_id=user.id, name="Series", category="anime")
        db.session.add(collection)
        db.session.flush()
        for id, rating, genres in entries:
            db.session.add(Entry(
                collection_id=collection.id, source="anilist", external_id=str(id), type="anime", title="x",
                status="Completed", rating=rating, genres=[EntryGenre(genre=g) for g in genres],
            ))
        db.session.commit()
        return collection

    def test_favourite_needs_three_ratings(self):
        # Drama has the best average but only two ratings. Bob's and deleted entries must not count.
        self.own((201, 10, ["Drama"]), (202, 10, ["Drama"]), (203, None, ["Drama"]),
                 (204, 9, ["Fantasy"]), (205, 9, ["Fantasy"]), (206, 8, ["Fantasy", "Action"]),
                 (207, 5, ["Action"]), (208, 5, ["Action"]))
        self.sign_up("bob")
        self.own(*[(i, 10, ["Action"]) for i in range(301, 311)], name="bob")
        self.own(*[(i, 10, ["Drama"]) for i in range(401, 404)]).deleted_at = db.func.now()
        db.session.commit()
        page = self.call("GET", "/profile").text
        self.assertIn("Your favourite genre: Fantasy (avg 8.7 over 3 rated entries)", page)

    def test_favourite_without_ratings(self):
        self.own((201, None, ["Drama"]))
        self.assertIn("Your favourite genre: N/A", self.call("GET", "/profile").text)

    def test_hiding_still_shows_50(self):
        self.own(*[(i, None, ["Fantasy"]) for i in range(1, 6)])
        page = self.call("GET", "/?genre=Fantasy&hide=1").text
        self.assertEqual(page.count('class="ring"'), 50)
        for id, shown in ((5, False), (6, True), (55, True), (56, False)):
            self.assertEqual(f"Title {id}." in page, shown, id)

    def test_hidden_as_soon_as_it_is_added(self):
        self.assertIn("Title 1.", self.call("GET", "/?hide=1").text)
        self.call("POST", "/collections", data={"external_id": "1"})
        response = self.call("GET", "/?hide=1")
        self.assertNotIn("Title 1.", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_nothing_left(self):
        self.own((99, None, ["Action"]))
        self.assertIn("You have all of these already", self.call("GET", "/?genre=Action&hide=1").text)

    def test_backfill(self):
        self.own((1, None, []), (99, None, []), (4, None, ["Kept"]))
        self.assertEqual(backfill(), 2)
        saved = {e.external_id: sorted(g.genre for g in e.genres) for e in Entry.query}
        self.assertEqual(saved, {"1": ["Drama", "Fantasy"], "99": ["Action"], "4": ["Kept"]})
        self.assertEqual(backfill(), 0)
