"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from app import anilist
from app.models import AnilistCache, ApiCache, Collection, Entry, db
from tests import app

from scripts.update_released import update


def media(id, type, format, links=()):
    return {
        "id": id, "type": type, "format": format, "isAdult": False, "startDate": {"year": 2000 + id},
        "title": {"romaji": f"Title {id}", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None},
        "genres": ["Action", "Drama"], "episodes": 12, "chapters": 100, "volumes": 26 if format == "NOVEL" else None, "relations": {"edges": [{"relationType": kind, "node": {"id": to}} for kind, to in links]},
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
        patcher = patch("app.anilist._fetch", side_effect=fake_fetch)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call(client, "POST", "/signup",
                  data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def clear_cache(self):
        AnilistCache.query.delete()
        ApiCache.query.delete()
        db.session.commit()

    def add(self, client, external_id):
        return self.call(client, "POST", "/collections", data={"external_id": external_id})

    def test_search_is_cached(self):
        for q in ("Title", " title "):
            self.assertIn("Title 4", self.call(self.ana, "GET", "/add", query_string={"q": q}).text)
        self.assertEqual(self.fetch.call_count, 1)

    def test_suggestions_link_to_one_title_and_add_nothing(self):
        response = self.call(self.ana, "GET", "/suggest", query_string={"q": "title"})
        page = response.text
        self.assertEqual(response.headers["Cache-Control"], "private, max-age=300")
        self.assertIn("/add?q=title&amp;id=4", page)
        for label in ("TV · 2001", "Movie · 2003", "Novel · 2004", "Manga · 2005"):
            self.assertIn(label, page)
        self.assertEqual(Entry.query.count(), 0)
        picked = self.call(self.ana, "GET", "/add?q=title&id=4").text
        self.assertIn("Title 4", picked)
        self.assertNotIn("Title 5", picked)
        self.assertIn("Title 5", self.call(self.ana, "GET", "/add?q=title&id=999").text)
        self.assertEqual(self.fetch.call_count, 1)

    def test_suggestions_errors(self):
        self.assertEqual(self.call(self.ana, "GET", "/suggest?q=t").status_code, 400)
        self.assertEqual(self.call(app.test_client(), "GET", "/suggest?q=title").status_code, 302)
        self.fetch.side_effect = anilist.AniListError
        failed = self.call(self.ana, "GET", "/suggest?q=title")
        self.assertEqual(failed.status_code, 502)
        self.assertNotIn("Cache-Control", failed.headers)  # trying again must really try again

    def test_suggestions_without_a_match(self):
        self.fetch.side_effect = lambda *args, **kwargs: []
        self.assertIn("No results", self.call(self.ana, "GET", "/suggest?q=zzzz").text)

    def test_old_cache_is_refreshed_or_used_when_anilist_is_down(self):
        anilist.search("title")
        row = db.session.get(ApiCache, "search:v3:title")
        row.fetched_at -= timedelta(days=2)
        db.session.commit()
        self.fetch.side_effect = anilist.AniListError
        self.assertEqual(len(anilist.search("title")), 5)
        self.fetch.side_effect = fake_fetch
        anilist.search("title")
        self.assertEqual(self.fetch.call_count, 3)

    def stay(self, client, path, **data):
        """The way add.js sends it."""
        return self.call(client, "POST", path, data=data | {"stay": "1"})

    def titles(self):
        return sorted(e.external_id for e in Entry.query.join(Collection).filter(
            Entry.deleted_at.is_(None), Collection.deleted_at.is_(None)))

    def test_add_box_adds_nothing_until_saved(self):
        form = self.call(self.ana, "GET", "/add/1?stay=1").text
        self.assertNotIn("<html", form)
        self.assertIn('action="/add/1"', form)
        self.assertEqual(form.count(" checked"), 1)
        self.assertEqual(Collection.query.count(), 0)
        saved = self.stay(self.ana, "/add/1", external_id=["1", "2"], status_1="Watching", rating_1="9", progress_1="3").json
        self.assertEqual((saved["name"], saved["in_library"], saved["removed"]), ("Title 1", True, None))
        self.assertEqual(self.titles(), ["1", "2"])
        entry = Entry.query.filter_by(external_id="1").one()
        self.assertEqual((entry.status, entry.rating, entry.progress), ("Watching", 9, 3))
        # Again, as a second click would: no copies, and nothing for Undo to take out.
        self.assertIsNone(self.stay(self.ana, "/add/1", external_id=["1", "2"]).json["undo"])
        self.assertEqual(self.titles(), ["1", "2"])
        self.assertIn('action="/collections/', self.call(self.ana, "GET", "/add/1?stay=1").text)  # now it edits the series
        self.assertEqual(self.stay(self.bob, "/undo-add", **saved["undo"]).status_code, 404)
        self.assertEqual(self.stay(self.ana, "/undo-add", **saved["undo"]).status_code, 204)
        self.assertEqual(self.titles(), [])
        self.assertNotIn("Removed", self.call(self.ana, "GET", "/library").text)  # no second message later

    def test_add_box_errors_change_nothing(self):
        self.assertEqual(self.stay(self.ana, "/add/1").status_code, 400)  # nothing ticked
        self.assertEqual(self.stay(self.ana, "/add/1", external_id="1", rating_1="11").status_code, 400)
        self.assertEqual(self.call(self.ana, "GET", "/add/999?stay=1").status_code, 404)
        self.assertEqual(self.stay(self.ana, "/undo-add").status_code, 400)
        self.clear_cache()
        self.fetch.side_effect = anilist.AniListError
        self.assertEqual(self.call(self.ana, "GET", "/add/1?stay=1").status_code, 502)
        self.assertEqual(self.stay(self.ana, "/add/1", external_id="1").status_code, 502)
        self.assertEqual(self.stay(self.ana, "/collections", external_id="1").status_code, 502)
        self.assertEqual(Collection.query.count(), 0)

    def test_quick_add_undo_keeps_what_you_had(self):
        first = self.stay(self.ana, "/collections", external_id="1").json
        self.assertEqual(Entry.query.one().status, "Plan to watch")
        second = self.stay(self.ana, "/collections", external_id="2").json
        self.assertEqual(first["url"], second["url"])
        self.stay(self.ana, "/undo-add", **second["undo"])
        self.assertEqual(self.titles(), ["1"])
        self.stay(self.ana, "/undo-add", **first["undo"])
        self.assertEqual(self.titles(), [])

    def test_removing_in_the_add_box_can_be_undone(self):
        edit = self.stay(self.ana, "/collections", external_id="1").json["edit"]
        saved = self.stay(self.ana, edit, remove=str(Entry.query.one().id), remove_series="1").json
        self.assertFalse(saved["in_library"])
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.stay(self.ana, "/restore", **saved["removed"]).status_code, 204)
        self.assertEqual(self.titles(), ["1"])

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
        self.assertEqual([(e.unit, e.latest_released) for e in Entry.query.order_by(Entry.id)],
                         [("episode", 12), ("episode", 1), ("volume", 26)])
        self.assertEqual([g.genre for g in Entry.query.first().genres], ["Action", "Drama"])
        self.assertIn("3 entries", self.call(self.ana, "GET", "/library").text)

    def test_update_released_keeps_known_totals(self):
        self.add(self.ana, 4)
        self.add(self.ana, 5)
        with (patch.dict(MEDIA[4], volumes=27, status="FINISHED"), patch.dict(MEDIA[5], chapters=None, status="RELEASING")):
            self.assertEqual(update(), (2, 2))
        self.assertEqual({e.external_id: (e.latest_released, e.release_status) for e in Entry.query},
                         {"4": (27, "FINISHED"), "5": (100, "RELEASING")})

    def test_can_add_again_after_deleting_the_only_entry(self):
        path = self.add(self.ana, 1).location
        self.call(self.ana, "POST", f"/entries/{Entry.query.one().id}/delete")
        self.assertIn("Title 1", self.call(self.ana, "GET", path).text)
        self.call(self.ana, "POST", path, data={"external_id": "1"})
        self.assertEqual(Entry.query.filter_by(deleted_at=None).count(), 1)

    def test_checklist_saves_new_and_owned_entries_together(self):
        path = self.add(self.ana, 1).location
        page = self.call(self.ana, "GET", path).text
        self.assertRegex(page, r'id="panel-1"[^>]*Title 1" >')
        self.assertRegex(page, r'id="panel-4"[^>]*hidden disabled>')
        data = {"external_id": ["2", "4"],
                "status_1": "Watching", "rating_1": "", "progress_1": "5",
                "status_2": "Completed", "rating_2": "9", "progress_2": "12",
                "status_4": "Reading", "rating_4": "", "progress_4": "3",
                "status_3": "Completed", "rating_3": "10"}  # 3 isn't ticked
        self.assertEqual(self.call(self.ana, "POST", path, data=data).location, "/library")
        saved = {e.external_id: (e.status, e.rating, e.progress) for e in Entry.query}
        self.assertEqual(saved, {"1": ("Watching", None, 5), "2": ("Completed", 9, 12), "4": ("Reading", None, 3)})
        self.assertIn('<p class="toast" role="status">Saved</p>', self.call(self.ana, "GET", "/library").text)
        page = self.call(self.ana, "GET", path).text
        self.assertIn('name="progress_4" value="3" min="0" max="26"', page)
        self.assertIn('name="rating_2" value="9"', page)

    def test_checklist_saves_nothing_if_one_value_is_wrong(self):
        path = self.add(self.ana, 1).location
        for bad in ({"progress_4": "27"}, {"rating_4": "11"}, {"status_4": "Watching"}):
            data = {"external_id": ["2", "4"], "status_1": "Dropped", "rating_2": "9", **bad}
            self.assertEqual(self.call(self.ana, "POST", path, data=data).status_code, 400)
        self.assertEqual([(e.external_id, e.status) for e in Entry.query], [("1", "Plan to watch")])

    def test_checklist_without_a_total_allows_any_progress(self):
        path = self.add(self.ana, 1).location
        with patch.dict(MEDIA[2], episodes=None, status="RELEASING"):
            self.clear_cache()
            self.assertIn("ongoing", self.call(self.ana, "GET", path).text)
            self.call(self.ana, "POST", path, data={"external_id": "2", "progress_2": "1150"})
        self.assertEqual(Entry.query.filter_by(external_id="2").one().progress, 1150)

    def test_music_videos_are_hidden(self):
        with patch.dict(MEDIA[2], format="MUSIC"):
            page = self.call(self.ana, "GET", self.add(self.ana, 1).location).text
            self.assertNotIn("Title 2", page)
            self.assertIn("Title 4", page)
            self.assertNotIn("Title 2", self.call(self.ana, "GET", "/add?q=title").text)

    def test_notes_for_unreleased_titles_and_manga(self):
        path = self.add(self.ana, 5).location
        self.assertIn("2005 · 100 chapters out · In your library", self.call(self.ana, "GET", path).text)
        path = self.add(self.ana, 1).location
        self.clear_cache()
        with (patch.dict(MEDIA[2], status="NOT_YET_RELEASED", startDate={"year": 2027, "month": 10, "day": None}),
              patch.dict(MEDIA[4], status="NOT_YET_RELEASED", startDate={"year": None, "month": None, "day": None})):
            page = self.call(self.ana, "GET", path).text
        self.assertIn("<small>Not released yet · Air date: Oct 2027</small>", page)
        self.assertIn("<small>Not released yet</small>", page)

    def checklist_of_three(self):
        path = self.add(self.ana, 1).location
        self.call(self.ana, "POST", path, data={"external_id": ["2", "4"]})
        return path, {e.external_id: e.id for e in Entry.query}

    def active(self):
        return [e.external_id for e in Entry.query.filter_by(deleted_at=None).order_by(Entry.external_id)]

    def test_checklist_removes_and_saves_together(self):
        path, ids = self.checklist_of_three()
        self.assertIn(f'name="remove" value="{ids["2"]}" disabled', self.call(self.ana, "GET", path).text)
        data = {"remove": ids["2"], "external_id": "3", "status_1": "Watching"}
        self.assertEqual(self.call(self.ana, "POST", path, data=data).location, "/library")
        self.assertEqual(self.active(), ["1", "3", "4"])
        self.assertEqual(Entry.query.filter_by(external_id="1").one().status, "Watching")
        page = self.call(self.ana, "GET", "/library").text
        self.assertIn(f'name="entry_id" value="{ids["2"]}"', page)
        self.call(self.ana, "POST", "/restore", data={"entry_id": ids["2"]})
        self.assertEqual(self.active(), ["1", "2", "3", "4"])

    def test_checklist_can_remove_the_whole_series(self):
        path, ids = self.checklist_of_three()
        # Not everything is removed, so the series must stay even if the form asks for it.
        self.call(self.ana, "POST", path, data={"remove": ids["1"], "remove_series": "1"})
        self.assertIsNone(Collection.query.one().deleted_at)
        self.call(self.ana, "POST", path, data={"remove": [ids["2"], ids["4"]], "remove_series": "1"})
        self.assertIsNotNone(Collection.query.one().deleted_at)
        self.assertEqual(self.active(), ["2", "4"])  # hidden by the series, so Undo brings back exactly these
        self.call(self.ana, "POST", "/restore", data={"collection_id": Collection.query.one().id})
        self.assertIn("0 of 2 entries rated", self.call(self.ana, "GET", "/library").text)

    def test_checklist_can_keep_an_empty_series(self):
        path, ids = self.checklist_of_three()
        self.call(self.ana, "POST", path, data={"remove": list(ids.values())})
        self.assertIsNone(Collection.query.one().deleted_at)
        self.assertEqual(self.active(), [])

    def test_checklist_cannot_remove_someone_elses_entry(self):
        path, ids = self.checklist_of_three()
        theirs = self.add(self.bob, 1).location
        data = {"remove": ids["2"], "external_id": "3"}
        self.assertEqual(self.call(self.bob, "POST", theirs, data=data).status_code, 404)
        self.assertEqual(self.active(), ["1", "1", "2", "4"])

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
