"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from app import anilist
from app.models import ApiCache, Collection, Entry, EntryGenre, User, db
from tests import app

from scripts.backfill_genres import backfill


def media(id, *genres):
    return {
        "id": id, "type": "ANIME", "format": "TV", "startDate": {"year": 2020},
        "title": {"romaji": f"Title {id}.", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "averageScore": 86, "genres": list(genres), "relations": {"edges": []},
    }


# 60 Fantasy titles, so they take two pages. 1 to 3 are also Drama.
MEDIA = [media(i, "Fantasy", *(["Drama"] if i <= 3 else [])) for i in range(1, 61)] + [media(99, "Action")]


def fake_request(query, genres=None, ids=None, page=1, popularity=None):
    if "GenreCollection" in query:
        return {"GenreCollection": ["Action", "Drama", "Fantasy", "Hentai", "Slice of Life"]}
    found = [m for m in MEDIA if (not genres or genres[0] in m["genres"]) and (not ids or m["id"] in ids)]
    return {"Page": {"media": found[(page - 1) * 50:page * 50]}}


class RecommendTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.request = self.enterContext(patch("app.anilist._request", side_effect=fake_request))
        self.enterContext(patch("app.anilist._top_retry_at", 0))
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

    def test_login_required_and_top_is_gone(self):
        response = self.call("GET", "/recommend", app.test_client())
        self.assertTrue(response.location.startswith("/login"))
        self.assertEqual(self.call("GET", "/top").status_code, 404)

    def test_empty_library_starts_with_action(self):
        page = self.call("GET", "/recommend").text
        self.assertIn('aria-pressed="true">Action<', page)
        self.assertIn("Your favourite genre: N/A", page)
        self.assertIn("Title 99.", page)
        self.assertIn("8.6", page)
        self.assertNotIn("Hentai", page)

    def test_favourite_needs_three_ratings(self):
        # Drama has the best average but only two ratings. Bob's and deleted entries must not count.
        self.own((201, 10, ["Drama"]), (202, 10, ["Drama"]), (203, None, ["Drama"]),
                 (204, 9, ["Fantasy"]), (205, 9, ["Fantasy"]), (206, 8, ["Fantasy", "Action"]),
                 (207, 5, ["Action"]), (208, 5, ["Action"]))
        self.sign_up("bob")
        self.own(*[(i, 10, ["Action"]) for i in range(301, 311)], name="bob")
        self.own(*[(i, 10, ["Drama"]) for i in range(401, 404)]).deleted_at = db.func.now()
        db.session.commit()
        page = self.call("GET", "/recommend").text
        self.assertIn("Your favourite genre: Fantasy (avg 8.7 over 3 rated entries)", page)
        self.assertIn('aria-pressed="true">Fantasy<', page)

        page = self.call("GET", "/recommend?genre=Action").text
        self.assertIn('aria-pressed="true">Action<', page)
        self.assertEqual(page.count('aria-pressed="true"'), 1)
        self.assertIn("Your favourite genre: Fantasy", page)

    def test_most_common_genre_without_ratings(self):
        self.own((201, None, ["Drama"]), (202, None, ["Drama", "Action"]))
        page = self.call("GET", "/recommend").text
        self.assertIn("Your favourite genre: N/A", page)
        self.assertIn('aria-pressed="true">Drama<', page)

    def test_owned_titles_are_skipped_across_pages(self):
        self.own(*[(i, None, ["Fantasy"]) for i in range(1, 36)])
        page = self.call("GET", "/recommend?genre=Fantasy").text
        self.assertEqual(page.count('class="ring"'), 20)  # 15 left on page 1, 5 more from page 2
        for id, shown in ((35, False), (36, True), (55, True), (56, False)):
            self.assertEqual(f"Title {id}." in page, shown, id)

    def test_added_title_disappears_without_calling_anilist_for_the_list(self):
        self.assertIn("Title 1.", self.call("GET", "/recommend?genre=Fantasy").text)
        self.call("POST", "/collections", data={"external_id": "1"})
        calls = self.request.call_count
        response = self.call("GET", "/recommend?genre=Fantasy")
        self.assertNotIn("Title 1.", response.text)
        self.assertIn("Title 21.", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.request.call_count, calls)

    def test_nothing_left(self):
        self.own((99, None, ["Action"]))
        self.assertIn("You&#39;ve seen all the top Action anime. Try another genre.",
                      self.call("GET", "/recommend").text)

    def test_made_up_genre_is_rejected_and_not_saved(self):
        self.assertEqual(self.call("GET", "/recommend?genre=Nope").status_code, 404)
        self.assertEqual([row.key for row in ApiCache.query], ["genres:anime"])

    def test_failure_uses_saved_list_or_shows_a_message(self):
        self.call("GET", "/recommend?genre=Fantasy")
        for row in ApiCache.query:
            row.fetched_at -= timedelta(hours=13)
        db.session.commit()
        self.request.side_effect = anilist.AniListError
        page = self.call("GET", "/recommend?genre=Fantasy")
        self.assertEqual(page.status_code, 200)
        for text in ("Title 1.", "last saved copy", ">Drama<"):
            self.assertIn(text, page.text)
        page = self.call("GET", "/recommend?genre=Action")  # never saved
        self.assertEqual(page.status_code, 200)
        self.assertIn("load the list right now", page.text)
        self.assertNotIn("seen all", page.text)

    def test_backfill(self):
        self.own((1, None, []), (99, None, []), (4, None, ["Kept"]))
        self.assertEqual(backfill(), 2)
        saved = {e.external_id: sorted(g.genre for g in e.genres) for e in Entry.query}
        self.assertEqual(saved, {"1": ["Drama", "Fantasy"], "99": ["Action"], "4": ["Kept"]})
        self.assertEqual(backfill(), 0)
