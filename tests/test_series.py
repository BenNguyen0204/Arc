"""Series on Discover and Recommend. Uses a temporary in-memory database and a fake AniList."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from app import anilist, news, series
from app.models import Collection, Entry, Series, SeriesPart, User, db
from tests import app


def media(id, title, score, *links, type="ANIME", format="TV", year=2006, popularity=90000, genres=("Action",)):
    return {
        "id": id, "type": type, "format": format, "status": "FINISHED", "isAdult": False,
        "startDate": {"year": year, "month": 1, "day": 1}, "title": {"romaji": title, "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None}, "genres": list(genres),
        "episodes": 12, "chapters": None, "volumes": None, "averageScore": score, "popularity": popularity,
        "relations": {"edges": [{"relationType": kind, "node": {"id": to}} for kind, to in links]},
    }


MEDIA = {m["id"]: m for m in (
    media(1, "Gintama", 90, ("ADAPTATION", 2), type="MANGA", format="MANGA", year=2003),
    media(2, "Gintama TV", 80, ("SOURCE", 1), ("SEQUEL", 3), ("SIDE_STORY", 4), ("SIDE_STORY", 5), ("CHARACTER", 10)),
    media(3, "Gintama Season 2", 90, ("PREQUEL", 2), year=2011, genres=("Action", "Drama")),
    media(4, "Gintama Movie", None, ("PARENT", 2), format="MOVIE", year=2010, popularity=100),
    media(5, "Gintama OVA", 10, ("PARENT", 2), format="OVA", year=2012, popularity=100),
    media(10, "Frieren", 91, ("SEQUEL", 11), ("CHARACTER", 2), year=2023),
    media(11, "Frieren Season 2", 93, ("PREQUEL", 10), year=2026),
    media(20, "Less known", 95, popularity=40000),
    media(21, "Not rated yet", None),
)}


def fake_fetch(query, ids=None, popularity=None, page=1):
    if ids is not None:
        return [MEDIA[id] for id in ids if id in MEDIA]
    found = [m for m in MEDIA.values() if m["type"] == "ANIME" and m["popularity"] > popularity]
    return found[(page - 1) * 50:page * 50]


class SeriesTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.fetch = self.enterContext(patch("app.anilist._fetch", side_effect=fake_fetch))
        self.enterContext(patch("app.anilist.anime_genres", return_value=["Action", "Drama"]))
        self.client = app.test_client()
        self.call("POST", "/signup", data={"username": "ana", "password": "correct horse"})

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def refresh(self):
        with app.app_context():
            return series.refresh()

    def own(self, id):
        collection = Collection(user_id=User.query.one().id, name="Mine", category="anime")
        db.session.add(collection)
        db.session.flush()
        db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(id), type="anime",
                             title="x", status="Watching"))
        db.session.commit()
        return collection

    def test_seasons_become_one_series(self):
        self.assertEqual(self.refresh(), 3)
        row = db.session.get(Series, 1)
        self.assertEqual((row.title, row.cover_url, row.first_id), ("Gintama", "https://img/1.jpg", "2"))
        self.assertEqual({p.external_id for p in SeriesPart.query.filter_by(root_id=1)}, {"1", "2", "3", "4", "5"})
        page = self.call("GET", "/").text
        self.assertEqual(page.count('class="ring"'), 2)
        self.assertNotIn("Gintama Season 2", page)
        self.assertLess(page.index("Frieren"), page.index("https://img/1.jpg"))  # best first

    def test_average_skips_parts_without_a_score(self):
        self.refresh()
        row = db.session.get(Series, 1)
        # 80 and 90. Not the film without a score, the OVA or the manga.
        self.assertEqual((row.score, row.parts), (8.5, 2))
        self.assertIn("8.5 · 2 parts", self.call("GET", "/").text)

    def test_long_series_stays_one(self):
        # More than the 6 hops franchise_root walks, so the last seasons don't find the first one.
        seasons = {
            100 + n: media(100 + n, f"Long {n}", 70, *([("PREQUEL", 99 + n)] if n else []),
                           *([("SEQUEL", 101 + n)] if n < 9 else []), year=2000 + n) for n in range(10)
        }
        with patch.dict(MEDIA, seasons, clear=True):
            self.assertEqual(self.refresh(), 1)
        self.assertEqual([(row.title, row.parts) for row in Series.query], [("Long 0", 10)])

    def test_genre_matches_if_any_part_has_it(self):
        self.refresh()
        page = self.call("GET", "/?genre=Drama").text
        self.assertIn("https://img/1.jpg", page)
        self.assertNotIn("Frieren", page)

    def test_series_in_library_is_not_recommended(self):
        self.refresh()
        page = self.call("GET", "/recommend?genre=Action").text
        for title in ("Frieren", "Gintama", "Less known"):
            self.assertIn(title, page)
        collection = self.own(11)  # only season 2, and season 1 is the root
        page = self.call("GET", "/recommend?genre=Action").text
        self.assertNotIn("Frieren", page)
        self.assertIn("Gintama", page)
        page = self.call("GET", "/").text
        self.assertIn("Frieren", page)
        self.assertEqual(page.count("In library"), 1)
        collection.deleted_at = db.func.now()
        db.session.commit()
        self.assertIn("Frieren", self.call("GET", "/recommend?genre=Action").text)

    def test_pages_never_ask_anilist(self):
        self.assertIn("being put together", self.call("GET", "/").text)
        self.assertIn("being put together", self.call("GET", "/recommend").text)
        self.refresh()
        self.fetch.reset_mock()
        for path in ("/", "/?genre=Drama", "/recommend"):
            self.assertEqual(self.call("GET", path).status_code, 200)
        self.fetch.assert_not_called()

    def test_background_job_runs_once_a_day_and_keeps_the_old_list(self):
        news._refresh_series_quietly()
        self.fetch.reset_mock()
        news._refresh_series_quietly()
        self.fetch.assert_not_called()
        Series.query.update({"updated_at": Series.query.first().updated_at - timedelta(hours=25)})
        db.session.commit()
        self.fetch.side_effect = anilist.AniListError
        with self.assertLogs(app.logger, "WARNING"):
            news._refresh_series_quietly()
        page = self.call("GET", "/").text
        self.assertIn("Frieren", page)
        self.assertIn("Updated 25 hours ago", page)

    def test_background_requests_wait_and_try_again(self):
        with patch("app.anilist._ask", side_effect=[anilist.AniListError, "data"]) as ask, \
                patch("app.anilist.time.sleep") as sleep, app.app_context():
            anilist.g.anilist_patient = True
            self.assertEqual(anilist._request("query"), "data")
        self.assertEqual((ask.call_count, [call.args[0] for call in sleep.call_args_list]), (2, [3, 65]))
