"""How titles are grouped into series, and Discover. Uses a temporary in-memory database and a fake AniList."""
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
    media(20, "Less known", 95, popularity=50000),
    media(21, "Not rated yet", None),
)}


def fake_fetch(query, ids=None, popularity=None, page=1, genres=None):
    if ids is not None:
        return [MEDIA[id] for id in ids if id in MEDIA]
    found = [m for m in MEDIA.values() if m["type"] == "ANIME" and m["popularity"] > popularity
             and (not genres or genres[0] in m["genres"])]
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
        self.assertEqual(self.refresh(), 3)  # with Less known, which only shows under its genre
        self.assertNotIn("Less known", self.call("GET", "/").text)
        self.assertIn("Less known", self.call("GET", "/?genre=Action").text)
        row = db.session.get(Series, 2)  # the show, not the manga it comes from
        self.assertEqual((row.title, row.cover_url, row.first_id), ("Gintama TV", "https://img/2.jpg", "2"))
        self.assertEqual({p.external_id for p in SeriesPart.query.filter_by(root_id=2)}, {"1", "2", "3", "4", "5"})
        page = self.call("GET", "/").text
        self.assertEqual(page.count('class="ring"'), 2)
        self.assertNotIn("Gintama Season 2", page)
        self.assertLess(page.index("Frieren"), page.index("https://img/2.jpg"))  # best first

    def test_average_skips_parts_without_a_score(self):
        self.refresh()
        row = db.session.get(Series, 2)
        # 80 and 90. Not the film without a score, the OVA or the manga.
        self.assertEqual((row.score, row.parts, row.started), (8.5, 2, "2011-01-01"))
        self.assertIn("8.5 · 2 parts", self.call("GET", "/").text)

    def test_small_extras_do_not_count(self):
        extras = {
            12: media(12, "Mini", 70, ("PARENT", 10), format="ONA", popularity=11000),
            13: media(13, "Short", 60, ("PARENT", 10), format="TV_SHORT", popularity=11000),
            14: media(14, "Big web season", 80, ("PREQUEL", 11), format="ONA", year=2027),
            15: media(15, "Manga", 20, ("PARENT", 10), type="MANGA", format="MANGA", year=2024),
            16: media(16, "Novel", 10, ("PARENT", 15), type="MANGA", format="NOVEL", year=2025),
        }
        first = media(10, "Frieren", 91, ("SEQUEL", 11), *(("SIDE_STORY", id) for id in extras), year=2023)
        with patch.dict(MEDIA, extras | {10: first}):
            self.refresh()
        row = db.session.get(Series, 10)
        self.assertEqual((row.score, row.parts), (8.8, 3))  # 91, 93 and 80
        self.assertEqual(SeriesPart.query.filter_by(root_id=10).count(), 7)  # they still belong to the series

    def test_long_series_stays_one(self):
        # More than the 6 hops franchise_root walks, so the last seasons don't find the first one.
        seasons = {
            100 + n: media(100 + n, f"Long {n}", 70, *([("PREQUEL", 99 + n)] if n else []),
                           *([("SEQUEL", 101 + n)] if n < 9 else []), year=2000 + n) for n in range(10)
        }
        with patch.dict(MEDIA, seasons, clear=True):
            self.assertEqual(self.refresh(), 1)
        self.assertEqual([(row.title, row.parts) for row in Series.query], [("Long 0", 10)])

    def test_root_with_a_root_of_its_own(self):
        # From the film, the special is the only thing found above it. From the special, the show is.
        titles = {
            201: media(201, "Show", 80, ("SIDE_STORY", 202), year=2000),
            202: media(202, "Special", 70, ("PARENT", 201), ("SIDE_STORY", 203), year=2001),
            203: media(203, "Film", 60, ("PARENT", 202), format="MOVIE", year=2002),
        }

        def root(id):
            found = {201: 201, 202: 201, 203: 202}.get(int(id))
            return found and anilist.title(titles[found])

        with patch.dict(MEDIA, titles, clear=True), patch("app.anilist.franchise_root", side_effect=root):
            self.assertEqual(self.refresh(), 1)
        self.assertEqual([(row.title, row.score, row.parts) for row in Series.query], [("Show", 7, 3)])

    def gurren(self):
        # The real links on AniList: only ALTERNATIVE joins the films to the show.
        return {
            2001: media(2001, "Gurren Lagann", 85, ("ALTERNATIVE", 4107), ("ALTERNATIVE", 4565), year=2007),
            4107: media(4107, "Childhood's End", 80, ("SEQUEL", 4565), ("ALTERNATIVE", 2001), format="MOVIE", year=2008),
            4565: media(4565, "Lagann-hen", 84, ("PREQUEL", 4107), ("ALTERNATIVE", 2001), format="MOVIE", year=2009),
        }

    def test_films_that_retell_a_show_join_it(self):
        with patch.dict(MEDIA, self.gurren(), clear=True):
            self.assertEqual(self.refresh(), 1)
        self.assertEqual([(row.title, row.score, row.parts) for row in Series.query], [("Gurren Lagann", 8.3, 3)])
        self.own(2001)
        page = self.call("GET", "/").text
        self.assertEqual(page.count("In library"), 1)
        self.assertNotIn("Childhood", page)

    def test_a_special_that_retells_one_show_joins_it(self):
        # The real links on AniList: Steins;Gate 0 only leads to a special, and only ALTERNATIVE joins that to the show.
        titles = {
            9253: media(9253, "Steins;Gate", 90, ("ALTERNATIVE", 21624), ("SIDE_STORY", 11577), year=2011),
            11577: media(11577, "Déjà vu", 84, ("PARENT", 9253), format="MOVIE", year=2013),
            21624: media(21624, "Divide By Zero", 80, ("ALTERNATIVE", 9253), ("SEQUEL", 21127), format="OVA", year=2015)
            | {"episodes": 1},
            21127: media(21127, "Steins;Gate 0", 84, ("PREQUEL", 21624), year=2018),
        }
        with patch.dict(MEDIA, titles, clear=True):
            self.assertEqual(self.refresh(), 1)
            self.assertEqual([(row.title, row.parts) for row in Series.query], [("Steins;Gate", 3)])
        # A special about two shows, like Fate/Grand Order: First Order, or a whole remake, joins neither.
        other = media(9000, "Other show", 70, year=2000)
        two = titles[21624] | {"relations": {"edges": titles[21624]["relations"]["edges"] + [
            {"relationType": "ALTERNATIVE", "node": {"id": 9000}}]}}
        for special in (two, titles[21624] | {"episodes": 13}):
            with patch.dict(MEDIA, titles | {21624: special, 9000: other}, clear=True):
                self.refresh()
            self.assertEqual({row.title: row.parts for row in Series.query},
                             {"Steins;Gate": 2, "Steins;Gate 0": 1, "Other show": 1})

    def test_merged_by_hand(self):
        # AniList only links the new Mononoke films as OTHER.
        titles = {
            2246: media(2246, "Mononoke", 84, ("OTHER", 151117), year=2007),
            151117: media(151117, "Mononoke film", 80, ("OTHER", 2246), ("SEQUEL", 179852), format="MOVIE", year=2024),
            179852: media(179852, "Mononoke film 2", 82, ("PREQUEL", 151117), format="MOVIE", year=2025),
        }
        with patch.dict(MEDIA, titles, clear=True):
            self.assertEqual(self.refresh(), 1)
            with app.app_context():
                self.assertEqual(anilist.franchise_root(179852)["title"], "Mononoke")  # what adding to the library uses
        self.assertEqual([(row.title, row.parts) for row in Series.query], [("Mononoke", 3)])

    def test_kept_apart_by_hand(self):
        # AniList calls Sunshine!! a sequel, but it is about another group. Nijigasaki is only an ALTERNATIVE.
        titles = {
            15051: media(15051, "Love Live!", 74, ("SEQUEL", 20766), ("ALTERNATIVE", 113970), year=2013),
            20766: media(20766, "Love Live! film", 80, ("PREQUEL", 15051), ("SEQUEL", 21584), format="MOVIE", year=2015),
            21584: media(21584, "Sunshine!!", 72, ("PREQUEL", 20766), ("SEQUEL", 98349), year=2016),
            98349: media(98349, "Sunshine!! 2", 75, ("PREQUEL", 21584), year=2017),
            113970: media(113970, "Nijigasaki", 76, ("ALTERNATIVE", 15051), year=2020),
        }
        with patch.dict(MEDIA, titles, clear=True):
            self.assertEqual(self.refresh(), 3)
            self.assertEqual({row.title: row.parts for row in Series.query}, {"Love Live!": 2, "Sunshine!!": 2, "Nijigasaki": 1})
            self.own(15051)
            for id in (98349, 113970):  # they don't join it in the library either
                self.call("POST", "/collections", data={"external_id": id})
        self.assertEqual({c.name for c in Collection.query}, {"Mine", "Sunshine!!", "Nijigasaki"})

    def test_checklist_of_a_film_still_offers_its_sequel(self):
        with patch.dict(MEDIA, self.gurren(), clear=True), app.app_context():
            self.assertEqual({t["external_id"] for t in anilist.checklist(["4107"])}, {"2001", "4107", "4565"})

    def test_separate_shows_stay_separate(self):
        # Like Fate: shows that are versions of each other, and a film with a prequel that links to all of them.
        titles = {
            301: media(301, "Fate/Zero", 83, ("SEQUEL", 304), ("CHARACTER", 303), year=2011),
            302: media(302, "Fate/EXTRA", 62, ("ALTERNATIVE", 304), ("ALTERNATIVE", 303), year=2018),
            303: media(303, "Fate/Grand Order", 78, ("ALTERNATIVE", 302), ("ALTERNATIVE", 304), ("CHARACTER", 301), year=2019),
            304: media(304, "Heaven's Feel", 80, ("PREQUEL", 301), ("ALTERNATIVE", 302), ("ALTERNATIVE", 303),
                       format="MOVIE", year=2017),
            305: media(305, "Crossover film", 70, ("CHARACTER", 301), ("OTHER", 302), format="MOVIE", year=2020),
            7193: media(7193, "Blue Literature Series", 77, ("ALTERNATIVE", 306), year=2009),
            306: media(306, "HUMAN LOST", 58, ("ALTERNATIVE", 7193), format="MOVIE", year=2019),
        }
        with patch.dict(MEDIA, titles, clear=True):
            self.refresh()
        self.assertEqual({row.title: row.parts for row in Series.query}, {
            "Fate/Zero": 2, "Fate/EXTRA": 1, "Fate/Grand Order": 1, "Crossover film": 1,
            "Blue Literature Series": 1, "HUMAN LOST": 1,
        })

    def test_conan_is_a_mystery_and_not_music(self):
        # Like AniList: a manga, a show and many films, one of them about music, and a music video.
        films = range(10, 45)
        titles = {
            1: media(1, "Conan manga", 80, ("ADAPTATION", 2), type="MANGA", format="MANGA", year=1994, genres=("Romance",)),
            2: media(2, "Detective Conan", 81, ("SOURCE", 1), ("SIDE_STORY", 3), ("SIDE_STORY", 4), ("SIDE_STORY", 5),
                     *(("SIDE_STORY", id) for id in films), year=1996, genres=("Mystery", "Comedy")),
            3: media(3, "Theme song", 10, ("PARENT", 2), format="MUSIC", year=1990, genres=("Music",)),
            4: media(4, "Trailer", 10, ("PARENT", 2), format="ONA", year=1991, popularity=500, genres=("Music",)),
            5: media(5, "Special", 10, ("PARENT", 2), format="SPECIAL", year=1992, genres=("Music",)),
            **{id: media(id, f"Film {id}", 75, ("PARENT", 2), format="MOVIE", year=1990 + id,
                         genres=("Mystery", "Music") if id == 20 else ("Mystery", "Action")) for id in films},
        }
        with patch.dict(MEDIA, titles, clear=True):
            self.refresh()
        row = Series.query.one()
        # Comedy is only in the show, but that is the one the series is named after.
        self.assertEqual((row.title, row.parts, row.genres), ("Detective Conan", 36, "Mystery, Action, Comedy"))
        parts = {part.external_id for part in SeriesPart.query}
        self.assertNotIn("3", parts)
        self.assertLessEqual({"1", "2", "4", "5"}, parts)  # the others still belong to it

    def test_series_is_named_after_its_first_show(self):
        def named(*titles):
            with patch.dict(MEDIA, {title["id"]: title for title in titles}, clear=True):
                self.refresh()
            return Series.query.one().title

        film = media(1, "Akira", 80, ("SEQUEL", 2), format="MOVIE", year=1988)
        show = media(2, "Akira show", 80, ("PREQUEL", 1), year=2020)
        self.assertEqual(named(film, show), "Akira show")
        self.assertEqual(named(film, show | {"status": "NOT_YET_RELEASED"}), "Akira")
        short = media(3, "Saiki", 80, ("SEQUEL", 4), format="TV_SHORT", year=2016)
        self.assertEqual(named(short, media(4, "Saiki 2", 80, ("PREQUEL", 3), year=2018)), "Saiki")

    def test_genre_matches_if_any_part_has_it(self):
        self.refresh()
        page = self.call("GET", "/?genre=Drama").text
        self.assertIn("https://img/2.jpg", page)
        self.assertNotIn("Frieren", page)

    def test_hide_my_series(self):
        self.refresh()
        collection = self.own(11)  # only season 2, and season 1 is the root
        page = self.call("GET", "/").text
        self.assertIn("Frieren", page)
        self.assertEqual(page.count("In library"), 1)
        page = self.call("GET", "/?hide=1").text
        self.assertNotIn("Frieren", page)
        self.assertIn("Gintama", page)
        self.assertIn('name="hide" value="1"', page)  # the genre buttons keep it on
        collection.deleted_at = db.func.now()
        db.session.commit()
        self.assertIn("Frieren", self.call("GET", "/?hide=1").text)

    def test_visitors_have_nothing_to_hide(self):
        self.refresh()
        self.client = app.test_client()
        page = self.call("GET", "/?hide=1").text
        self.assertIn("Frieren", page)
        self.assertNotIn("Hide my series", page)

    def test_pages_never_ask_anilist(self):
        self.assertIn("being put together", self.call("GET", "/").text)
        self.refresh()
        self.fetch.reset_mock()
        for path in ("/", "/?genre=Drama", "/?hide=1", "/profile"):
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
            anilist.g.anilist_pace = 3
            self.assertEqual(anilist._request("query"), "data")
        self.assertEqual((ask.call_count, [call.args[0] for call in sleep.call_args_list]), (2, [3, 65]))
