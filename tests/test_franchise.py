"""Uses a temporary in-memory database and a fake AniList."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from app import anilist
from app.models import AnilistCache, Collection, Entry, User, db
from tests import app

from scripts import fix_series
from scripts.create_tables import create


def media(id, title, type, format, year, *links, english=None):
    return {
        "id": id, "type": type, "format": format, "status": "FINISHED", "isAdult": False,
        "startDate": {"year": year, "month": 1, "day": 1}, "title": {"romaji": title, "english": english},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": "#123456"}, "genres": [],
        "episodes": 1, "chapters": 1, "volumes": 1,
        "relations": {"edges": [{"relationType": kind, "node": {"id": to}} for kind, to in links]},
    }


# The real shape of One Piece on AniList: the fan letter's source is a spin-off novel, not the main manga.
MEDIA = {m["id"]: m for m in (
    media(1, "FAN LETTER", "ANIME", "SPECIAL", 2024, ("SOURCE", 2), ("PARENT", 3), ("CHARACTER", 50)),
    media(2, "Mugiwara Stories", "MANGA", "NOVEL", 2017, ("PARENT", 4), ("ADAPTATION", 1)),
    media(3, "ONE PIECE", "ANIME", "TV", 1999, ("SOURCE", 4), ("SIDE_STORY", 1), ("SIDE_STORY", 6), ("PREQUEL", 5)),
    media(4, "ONE PIECE", "MANGA", "MANGA", 1997, ("ADAPTATION", 3), ("PREQUEL", 5), english="One Piece"),
    media(5, "Monsters", "MANGA", "ONE_SHOT", 1994, ("SEQUEL", 4)),
    media(6, "FILM RED", "ANIME", "MOVIE", 2022, ("PARENT", 3)),
    media(50, "Dragon Ball", "MANGA", "MANGA", 1984),
    media(60, "Only a film", "ANIME", "MOVIE", 2016),
    # A chain of prequels: 100 is 8 hops above 108.
    *(media(100 + n, f"Part {n}", "ANIME", "TV", 2000 + n, *([("PREQUEL", 99 + n)] if n else [])) for n in range(9)),
)}


class FranchiseTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.fetch = self.enterContext(patch(
            "app.anilist._fetch", side_effect=lambda query, ids: [MEDIA[id] for id in ids if id in MEDIA]
        ))
        self.enterContext(patch("app.mangadex._get", side_effect=anilist.AniListError))
        self.client = app.test_client()
        self.call("POST", "/signup", data={"username": "ana", "password": "correct horse"})

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, method, path, **kwargs):
        with app.app_context():
            return self.client.open(path, method=method, **kwargs)

    def add(self, id):
        return self.call("POST", "/collections", data={"external_id": id})

    def library(self):
        return {
            c.name: [e.title for e in Entry.query.filter_by(collection_id=c.id, deleted_at=None).order_by(Entry.id)]
            for c in Collection.query.filter_by(deleted_at=None).order_by(Collection.id)
        }

    def test_root(self):
        for id, root in ((1, "One Piece"), (6, "One Piece"), (4, "One Piece"), (5, "Monsters"), (60, "Only a film"),
                         (106, "Part 0"), (108, "Part 2")):
            self.assertEqual(anilist.franchise_root(id)["title"], root, id)
        self.assertIsNone(anilist.franchise_root(999))

    def root(self, id):
        with app.app_context():  # like a new request: nothing in memory
            try:
                return anilist.franchise_root(id)["title"]
            finally:
                anilist.save_lookups()

    def fetched(self):
        ids = [id for call in self.fetch.call_args_list for id in call.kwargs["ids"]]
        self.fetch.reset_mock()
        return ids

    def test_finished_titles_are_kept_for_7_days(self):
        self.root(1)
        self.assertTrue(self.fetched())
        self.root(3)
        self.assertEqual(self.fetched(), [])
        for age, asks in ((6, False), (2, True)):  # 6 days old, then 8
            AnilistCache.query.update({"fetched_at": AnilistCache.query.first().fetched_at - timedelta(days=age)})
            db.session.commit()
            if asks:
                self.fetch.side_effect = anilist.AniListError
            self.assertEqual(self.root(1), "One Piece")  # old data when AniList is down
            self.assertEqual(bool(self.fetched()), asks)

    def test_ongoing_titles_are_kept_for_1_day(self):
        for status in ("RELEASING", "NOT_YET_RELEASED"):
            with patch.dict(MEDIA[4], status=status):
                AnilistCache.query.delete()
                db.session.commit()
                self.root(1)
                self.fetched()
                for hours, asked in ((23, []), (2, [4])):  # 23 hours old, then 25
                    AnilistCache.query.update(
                        {"fetched_at": AnilistCache.query.first().fetched_at - timedelta(hours=hours)})
                    db.session.commit()
                    self.root(1)
                    self.assertEqual(self.fetched(), asked)

    def test_no_id_is_fetched_twice(self):
        self.add(1)
        ids = self.fetched()
        self.assertEqual(len(ids), len(set(ids)))

    def test_neighbours_come_along(self):
        full = {id: {**m, "relations": {"edges": [
            {**edge, "node": MEDIA[edge["node"]["id"]]} for edge in m["relations"]["edges"]
        ]}} for id, m in MEDIA.items()}
        self.fetch.side_effect = lambda query, ids: [full[id] for id in ids]
        self.assertEqual(self.root(1), "One Piece")
        self.assertEqual(self.fetched(), [1, 4, 5])  # 2 and 3 came with 1

    def test_joining_a_series_does_not_walk_to_the_root(self):
        self.add(105)
        AnilistCache.query.delete()
        db.session.commit()
        self.fetched()
        self.add(107)
        self.assertEqual(self.fetched(), [107, 106])  # 106 links to 105, which is owned
        self.assertEqual(Collection.query.count(), 1)

    def test_finished_lookups_survive_an_error(self):
        self.fetch.side_effect = [[MEDIA[1]], anilist.AniListError]
        self.assertEqual(self.add(1).status_code, 502)
        self.assertEqual([row.anilist_id for row in AnilistCache.query], [1])

    def test_new_series_is_named_after_the_root(self):
        path = self.add(1).location
        self.assertEqual(self.library(), {"One Piece": ["FAN LETTER"]})
        self.assertEqual(Collection.query.one().cover_url, "https://img/4.jpg")
        page = self.call("GET", path).text
        self.assertIn("FAN LETTER<small>2024 · In your library", " ".join(page.split()).replace("> ", ">").replace(" <", "<"))
        self.assertIn('data-title="FAN LETTER"', page)
        self.assertIn('id="panel-3"', page)

    def test_related_titles_join_the_same_series(self):
        first = self.add(6).location
        for id in (1, 3, 4, 5):
            self.assertEqual(self.add(id).location, first, id)
        self.add(50)  # only linked as CHARACTER, so not related
        self.assertEqual(self.library(), {
            "One Piece": ["FILM RED", "FAN LETTER", "ONE PIECE", "One Piece", "Monsters"], "Dragon Ball": ["Dragon Ball"],
        })

    def test_unknown_title_and_anilist_down(self):
        self.assertEqual(self.add(999).status_code, 404)
        self.fetch.side_effect = anilist.AniListError
        self.assertEqual(self.add(1).status_code, 502)
        self.assertEqual(self.library(), {})

    def old_library(self):
        """Series the way they were made before: each named after the first title added."""
        user = User.query.one()
        for id in (1, 6, 50):
            title = MEDIA[id]["title"]["romaji"]
            collection = Collection(user_id=user.id, name=title, category="anime", cover_url=f"https://img/{id}.jpg")
            db.session.add(collection)
            db.session.flush()
            db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(id), type="anime",
                                 title=title, status="Completed", rating=8))
        db.session.commit()

    def test_fix_series_asks_first(self):
        self.old_library()
        before = self.library()
        with patch("builtins.input", return_value="no"), patch("builtins.print") as output:
            fix_series.main()
        text = "\n".join(str(call.args[0]) for call in output.call_args_list)
        self.assertIn('Rename "FAN LETTER" to "One Piece"', text)
        self.assertIn('Merge "FILM RED" (1 entry) into "One Piece"', text)
        self.assertNotIn("Dragon Ball", text)
        self.assertEqual(self.library(), before)

        with patch("builtins.input", return_value="yes"), patch("builtins.print"):
            fix_series.main()
        self.assertEqual(self.library(), {"One Piece": ["FAN LETTER", "FILM RED"], "Dragon Ball": ["Dragon Ball"]})
        self.assertEqual(Collection.query.count(), 3)  # the merged one is hidden, not deleted
        with patch("builtins.input", side_effect=AssertionError), patch("builtins.print") as output:
            fix_series.main()
        output.assert_called_once_with("Nothing to fix.")

    def test_create_adds_the_missing_column(self):
        self.old_library()
        db.session.execute(db.text("ALTER TABLE entries DROP COLUMN release_status"))
        db.session.commit()
        create()
        create()
        self.assertEqual([entry.release_status for entry in Entry.query], [None, None, None])
