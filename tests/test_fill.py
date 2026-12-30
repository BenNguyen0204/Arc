"""Genres with few well known series get less known ones. Uses a temporary in-memory database and a fake AniList."""
import io
import json
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from app import anilist, series
from app.models import GenreList, Series, SeriesPart, db
from tests import app
from tests.test_series import media

# 10 well known Mecha series, 130 less known ones and 5 hardly anyone knows, with the best scores.
MEDIA = {n: media(n, f"Series {n}.", 90 - n / 10, genres=("Mecha",), popularity=90000 if n <= 10 else 6000) for n in range(1, 141)}
MEDIA |= {n: media(n, f"Obscure {n}.", 99, genres=("Mecha",), popularity=900) for n in range(201, 206)}


def answer(request, timeout):
    asked = json.loads(request.data)["variables"]
    found = [
        m for id, m in MEDIA.items() if id in asked["ids"]
    ] if "ids" in asked else [m for m in MEDIA.values() if m["popularity"] > asked["popularity"]]
    page = asked.get("page", 1)
    return io.BytesIO(json.dumps({"data": {"Page": {"media": found[(page - 1) * 50:page * 50]}}}).encode())


def too_many(request, timeout):
    raise HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "7"}, None)


class FillTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.enterContext(patch("app.anilist.anime_genres", return_value=["Mecha"]))
        self.sleep = self.enterContext(patch("app.anilist.time.sleep"))
        self.urlopen = self.enterContext(patch("app.anilist.urlopen", side_effect=answer))
        self.enterContext(patch.dict("app.series._failed", clear=True))
        self.addCleanup(series._loading.clear)
        self.jobs = []
        self.enterContext(patch(
            "app.series.run_in_background", side_effect=lambda job, *args: self.jobs.append((job, args))))
        self.client = app.test_client()
        self.call("POST", "/signup", data={"username": "ana", "password": "correct horse"})

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def mecha(self, more=""):
        """How many series the page shows, after checking the line below them."""
        page = self.call("GET", f"/?genre=Mecha{more}")
        self.assertEqual(page.status_code, 200)
        self.line = page.text.split('role="status">')[1].split("<")[0]
        self.assertNotIn("Obscure", page.text)
        return page.text.count('class="ring"')

    def refresh(self):
        with app.app_context():
            series.refresh()

    def run_job(self):
        job, args = self.jobs.pop()
        job(*args)
        db.session.expire_all()

    def only_well_known(self):
        """As if the list was saved before this genre was filled up."""
        self.refresh()
        for table in (SeriesPart, Series):
            db.session.execute(db.delete(table).where(table.root_id > 10))
        db.session.execute(db.delete(GenreList))
        db.session.commit()

    def test_a_refresh_gives_mecha_50(self):
        self.refresh()
        for sort in ("score", "popularity", "newest"):
            self.assertEqual((self.mecha(f"&sort={sort}"), self.line), (50, ""))
        self.assertEqual(self.call("GET", "/").text.count('class="ring"'), 10)  # All only has the well known ones
        self.call("POST", "/hidden-series/1")
        self.assertEqual(self.mecha("&hide=1"), 50)  # the next one came in
        self.assertEqual(self.jobs, [])

    def test_a_short_list_fills_up(self):
        self.only_well_known()
        refreshed = series.updated_at()
        self.assertEqual((self.mecha(), self.line), (10, "Loading more…"))
        self.mecha()
        self.assertEqual(len(self.jobs), 1)  # a second visit doesn't start it again
        self.run_job()
        self.assertEqual((self.mecha(), self.line), (50, ""))
        self.assertEqual(series.updated_at(), refreshed)  # or the daily refresh would be put off
        self.assertEqual(db.session.get(GenreList, "Mecha").next_page, 2)

    def test_it_goes_on_until_anilist_has_no_more(self):
        self.only_well_known()
        for id in range(1, 141):  # nothing is left to show
            db.session.execute(db.text("INSERT INTO hidden_series (user_id, root_anilist_id) VALUES (1, :id)"), {"id": id})
        db.session.commit()
        for _ in range(3):
            self.assertEqual((self.mecha(), self.line), (0, "Loading more…"))
            self.run_job()
        self.assertEqual((self.mecha(), self.line), (0, ""))
        self.assertEqual((self.jobs, Series.query.count()), ([], 140))

    def test_a_genre_without_any_list(self):
        self.assertEqual((self.mecha(), self.line), (0, "Loading more…"))
        self.run_job()
        self.assertEqual(self.mecha(), 50)
        with patch("app.series.refresh") as refresh:
            self.assertTrue(series.refresh_if_old())  # the full list is still to be made
        refresh.assert_called_once()

    def test_too_many_requests(self):
        self.only_well_known()
        self.mecha()
        self.urlopen.side_effect = too_many
        self.urlopen.reset_mock()
        self.sleep.reset_mock()
        with self.assertLogs(app.logger, "WARNING"):
            self.run_job()
        self.assertEqual(self.urlopen.call_count, 2)  # tried once more
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [1, 8])  # after Retry-After
        self.assertEqual((self.mecha(), self.line), (10, "Showing 10 series. More will load later."))
        self.assertEqual(self.jobs, [])  # not again right away
        series._failed["Mecha"] = time.monotonic()  # a minute later
        self.assertEqual((self.mecha(), self.line), (10, "Loading more…"))
        self.urlopen.side_effect = lambda *args, **kwargs: (
            too_many if self.urlopen.call_count == 3 else answer)(*args, **kwargs)
        self.run_job()
        self.assertEqual((self.mecha(), self.line), (50, ""))

    def test_a_failed_refresh_keeps_the_list(self):
        self.refresh()
        self.urlopen.side_effect = too_many
        with self.assertRaises(anilist.AniListError):
            self.refresh()
        self.assertEqual((self.mecha(), self.line), (50, ""))
