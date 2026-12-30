"""Uses a temporary in-memory database, never the real one."""
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import anilist
from app.models import Collection, Entry, EntryGenre, Series, SeriesPart, User, db
from app.routes import short_title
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

    def test_filter_by_score_and_type(self):
        self.own("Mixed", ("anime", 9), ("movie", 9), ("movie", 5), ("movie", None))
        db.session.add(Entry(collection_id=self.dune, source="anilist", external_id="2", type="movie", title="Removed film",
                             status="Completed", rating=9, deleted_at=db.func.now()))
        db.session.commit()

        def shown(query):
            page = self.call(self.ana, "GET", f"/library?{query}").text
            chip = re.search(r'class="filter.*?<span>(.*?)</span></span>', page, re.S)[1]
            small = re.findall(r"<small>([^<]*)</small>\s", page.split('class="note"')[0])
            return re.findall('data-name="(.*?)"', page), re.sub("<.*?>", "", chip), small

        self.assertEqual(shown("rating=10"), (["The Apothecary Diaries"], "Rated 10 · 1 entry", ["anime (10)"]))
        self.assertEqual(shown("rating=9&sort=name"), (["Dune", "Mixed"], "Rated 9 · 4 entries", [
            "movie (9)", "movie (9)", "anime (9)", "movie (9)"]))
        self.assertEqual(shown("type=film&sort=recent"), (["Mixed", "Dune"], "Films · 5 entries", [
            "movie (9)", "movie (5)", "movie", "movie (9)", "movie (9)"]))
        self.assertEqual(shown("type=film&rating=5")[1:], ("Rated 5 · Films · 1 entry", ["movie (5)"]))
        self.assertEqual(shown("rating=9&tab=western")[:2], (["Dune"], "Rated 9 · 2 entries"))
        self.assertEqual(shown("rating=3"), ([], "Rated 3 · 0 entries", []))
        page = self.call(self.ana, "GET", "/library?rating=9&q=dune").text
        self.assertIn("/library?tab=all&amp;sort=name&amp;q=dune&amp;rating=9", page)  # sorting keeps both
        self.assertIn('href="/library?tab=all&amp;sort=rating&amp;q=dune" title="Clear', page)
        self.assertIn('name="rating" value="9"', page)
        self.assertNotIn('class="filter', self.call(self.ana, "GET", "/library").text)
        for query in ("rating=11", "rating=0", "rating=x", "rating=", "type=nope", "type=movie"):
            self.assertEqual(self.call(self.ana, "GET", f"/library?{query}").status_code, 404, query)

    def test_filter_by_genre(self):
        def give(collection_id, *genres):
            for entry in Entry.query.filter_by(collection_id=collection_id):
                entry.genres = [EntryGenre(genre=genre) for genre in genres]

        give(self.dune, "Action", "Sci-Fi")
        give(self.apothecary, "Drama", "Mystery")
        give(self.berserk, "Action", "Drama")
        # On Discover, so it has the genres shown there, whatever its own entry says.
        known = self.own("Known", ("anime", 10))
        entry = Entry.query.filter_by(collection_id=known).one()
        entry.external_id, entry.genres = "77", [EntryGenre(genre="Horror")]
        db.session.add(Series(root_id=77, title="Known", first_id="77", score=8, parts=1, popularity=60000,
                              genres="Action, Slice of Life", updated_at=datetime.now(timezone.utc)))
        db.session.flush()
        db.session.add(SeriesPart(external_id="77", root_id=77))
        # One film out of 11 with Music doesn't make it a music series.
        films = self.own("Films", *[("movie", 5)] * 11, category="western")
        for n, entry in enumerate(Entry.query.filter_by(collection_id=films).order_by(Entry.id)):
            entry.genres = [EntryGenre(genre="Comedy")] + [EntryGenre(genre="Music")] * (n == 5)
        give(Collection.query.filter_by(name="Bob's series").one().id, "Romance")
        db.session.commit()

        def chips(query=""):
            page = self.call(self.ana, "GET", f"/library{query}").text
            return {name: int(count) for name, count in re.findall(r'data-genre="(.*?)".*?<span>(\d+)</span>', page)}

        self.assertEqual(chips(), {"Action": 3, "Comedy": 1, "Drama": 2, "Mystery": 1, "Sci-Fi": 1, "Slice of Life": 1})
        for genre, count in chips().items():
            self.assertEqual(len(self.names(f"?genre={genre.lower()}")), count, genre)
        self.assertEqual(self.names("?genre=action&sort=name"), ["berserk", "Dune", "Known"])
        self.assertEqual(self.names("?genre=action,drama"), ["berserk"])
        self.assertEqual(self.names("?genre=Drama,%20ACTION,"), ["berserk"])
        self.assertEqual(self.names("?genre=action&rating=10"), ["Known"])
        self.assertEqual(self.names("?genre=action&type=film"), ["Dune"])
        self.assertEqual(self.names("?genre=action&tab=western"), ["Dune"])
        self.assertEqual(chips("?genre=action"), {"Action": 3, "Drama": 1, "Sci-Fi": 1, "Slice of Life": 1})  # what is left
        self.assertEqual(chips("?genre=horror"), {"Horror": 0})
        self.assertIn("Nothing in your library matches", self.call(self.ana, "GET", "/library?genre=horror").text)
        page = self.call(self.ana, "GET", "/library?genre=action&rating=10").text
        self.assertIn("sort=name&amp;rating=10&amp;genre=action", page)  # sorting keeps both
        self.assertRegex(page, r'aria-current="true">Action <span>1</span>')
        self.assertRegex(self.call(self.ana, "GET", "/library").text, r'aria-current="true">All<')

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
        self.assertEqual(re.findall(r'https://img/.*-(\w+)\.jpg', page.split("<dialog")[0]), ["anime", "anime", "novel"])
        self.assertEqual(self.call(self.bob, "GET", path).status_code, 404)

    def save(self, client, entry_id, **data):
        return self.call(client, "POST", f"/entries/{entry_id}", data=data)

    def test_rating_and_status(self):
        novel = Entry.query.filter_by(collection_id=self.apothecary, type="novel").one().id
        self.assertIn("Score 7.5 out of 10", self.save(self.ana, novel, rating="5").text)
        self.assertIn("Average of 2 rated of 3 entries", self.save(self.ana, novel, status="Reading").text)
        entry = db.session.get(Entry, novel, populate_existing=True)
        self.assertEqual((entry.rating, entry.status), (5, "Reading"))
        page = self.call(self.ana, "GET", f"/collections/{self.apothecary}").text
        self.assertIn("<option selected>Reading</option>", page)
        self.assertRegex(page, 'Rate The Apothecary Diaries novel 5 out of 10" aria-pressed="true"')

        self.assertIn("Score 10.0 out of 10", self.save(self.ana, novel, rating="").text)
        entry = db.session.get(Entry, novel, populate_existing=True)
        self.assertEqual((entry.rating, entry.status), (None, "Reading"))

    def test_bad_or_foreign_saves_change_nothing(self):
        novel = Entry.query.filter_by(collection_id=self.apothecary, type="novel").one().id
        for data in ({}, {"rating": "0"}, {"rating": "11"}, {"rating": "x"}, {"status": "Watching"}, {"status": ""},
                     {"rating": "5", "status": "Nope"}):
            self.assertEqual(self.save(self.ana, novel, **data).status_code, 400, data)
        self.assertEqual(self.save(self.bob, novel, rating="5").status_code, 404)
        self.assertTrue(self.save(app.test_client(), novel, rating="5").location.startswith("/login"))
        entry = db.session.get(Entry, novel, populate_existing=True)
        self.assertEqual((entry.rating, entry.status), (None, "Completed"))

    def test_progress_and_note(self):
        novel = Entry.query.filter_by(collection_id=self.apothecary, type="novel").one()
        novel.latest_released = 3
        db.session.commit()
        novel = novel.id
        for progress in ("0", "3"):
            self.assertEqual(self.save(self.ana, novel, progress=progress).status_code, 200)
        for progress in ("4", "-1", "x", ""):
            self.assertEqual(self.save(self.ana, novel, progress=progress).status_code, 400, progress)
        note = "\nCà phê <b>&\nline 2"
        self.save(self.ana, novel, note=note)
        self.assertEqual(self.save(self.ana, novel, note="x" * 5001).status_code, 400)
        self.assertEqual(self.save(self.bob, novel, note="hi", progress="1").status_code, 404)
        entry = db.session.get(Entry, novel, populate_existing=True)
        self.assertEqual((entry.progress, entry.note), (3, note))
        page = self.call(self.ana, "GET", f"/collections/{self.apothecary}").text
        self.assertIn("\n\nCà phê &lt;b&gt;&amp;\nline 2</textarea>", page)
        self.assertIn("of 3 out", page)
        self.assertEqual(page.count('class="progress"'), 3)  # the light novel and two anime

        # A total that turns out lower than your progress must not block counting down.
        entry.latest_released = 1
        db.session.commit()
        self.assertEqual(self.save(self.ana, novel, progress="2").status_code, 200)
        self.assertEqual(self.save(self.ana, novel, progress="3").status_code, 400)
        self.save(self.ana, novel, note="")
        self.assertIsNone(db.session.get(Entry, novel, populate_existing=True).note)

    def test_progress_without_a_known_total(self):
        manga = Entry.query.filter_by(collection_id=self.berserk).one().id
        self.assertEqual(self.save(self.ana, manga, progress="1150").status_code, 200)
        path = f"/collections/{self.berserk}"
        for status, shown in ((None, False), ("FINISHED", False), ("RELEASING", True), ("NOT_YET_RELEASED", True)):
            db.session.get(Entry, manga).release_status = status
            db.session.commit()
            self.assertEqual(" ongoing" in self.call(self.ana, "GET", path).text, shown, status)
        book = Entry.query.filter_by(collection_id=self.dune, type="book").one().id
        self.assertEqual(self.save(self.ana, book, progress="1").status_code, 400)

    def test_films_and_one_episode_specials_have_a_checkbox(self):
        film = Entry.query.filter_by(collection_id=self.dune, type="movie").first().id
        self.assertEqual(self.call(self.ana, "GET", f"/collections/{self.dune}").text.count("data-watched"), 2)
        self.assertEqual(self.save(self.ana, film, progress="1", status="Completed").status_code, 200)
        self.assertEqual(self.save(self.ana, film, progress="2").status_code, 400)
        path = f"/collections/{self.apothecary}"
        self.assertNotIn("data-watched", self.call(self.ana, "GET", path).text)
        Entry.query.filter_by(collection_id=self.apothecary, type="anime").first().latest_released = 1
        db.session.commit()
        self.assertEqual(self.call(self.ana, "GET", path).text.count("data-watched"), 1)

    def test_rename(self):
        path = f"/collections/{self.dune}"
        response = self.call(self.ana, "POST", f"{path}/rename", data={"name": "  Dune   saga "})
        self.assertEqual(response.location, path)
        for bad in ("", "  ", "x" * 201):
            self.assertEqual(self.call(self.ana, "POST", f"{path}/rename", data={"name": bad}).status_code, 400)
        self.assertEqual(self.call(self.bob, "POST", f"{path}/rename", data={"name": "Mine"}).status_code, 404)
        self.assertEqual(db.session.get(Collection, self.dune, populate_existing=True).name, "Dune saga")

    def test_change_poster(self):
        path = f"/collections/{self.dune}/poster"
        book = Entry.query.filter_by(collection_id=self.dune, type="book").one().id
        other = Entry.query.filter_by(collection_id=self.berserk).one().id
        with patch("app.anilist.titles", side_effect=anilist.AniListError):  # works without AniList too
            self.assertEqual(self.call(self.ana, "POST", path, data={"entry_id": book}).status_code, 302)
        for client, entry in ((self.ana, other), (self.ana, ""), (self.bob, book)):
            self.assertEqual(self.call(client, "POST", path, data={"entry_id": entry}).status_code, 404)
        collection = db.session.get(Collection, self.dune, populate_existing=True)
        self.assertEqual(collection.cover_url, "https://img/Dune-book.jpg")

    def test_move_entry(self):
        manga = Entry.query.filter_by(collection_id=self.berserk).one().id
        bobs = Collection.query.filter_by(name="Bob's series").one().id
        path = f"/entries/{manga}/move"
        for client, target in ((self.ana, bobs), (self.ana, "x"), (self.ana, ""), (self.bob, bobs)):
            self.assertEqual(self.call(client, "POST", path, data={"collection_id": target}).status_code, 404)
        self.assertNotIn("Bob", self.call(self.ana, "GET", f"/collections/{self.berserk}").text)
        response = self.call(self.ana, "POST", path, data={"collection_id": self.dune})
        self.assertEqual(response.location, f"/collections/{self.dune}")
        page = self.call(self.ana, "GET", response.location).text
        self.assertIn("Moved to Dune", page)
        self.assertIn("of 4 entries", page)
        response = self.call(self.ana, "POST", path, data={"collection_id": "new"})
        self.assertIn("berserk manga", self.call(self.ana, "GET", response.location).text)
        self.assertIn("berserk manga", self.names())

    def undo(self, client, **data):
        return self.call(client, "POST", "/restore", data=data)

    def removed_rows(self):
        return [Model.query.filter(Model.deleted_at.isnot(None)).count() for Model in (Collection, Entry)]

    def test_short_title(self):
        rezero = "Re:ZERO -Starting Life in Another World-"
        for title, type, series, expected in (
            (f"{rezero} Season 4", "anime", rezero, "Season 4"),
            (rezero, "anime", "Re:ZERO", "-Starting Life in Another World-"),
            ("Dune: Part Two", "movie", "Dune", "Part Two"),
            ("Dune - Part Two", "movie", "Dune", "Part Two"),
            ("Dune", "novel", "Dune", "The light novel"),
            ("Overlord 2", "anime", "Overlord", "Overlord 2"),
            ("Berserker", "manga", "Berserk", "Berserker"),
            ("Tanya the Evil", "anime", "Dune", "Tanya the Evil"),
        ):
            self.assertEqual(short_title(title, type, series), expected)

    def test_remove_entry_and_undo(self):
        novel = Entry.query.filter_by(collection_id=self.apothecary, type="novel").one().id
        path = f"/collections/{self.apothecary}"
        self.assertIn('data-remove-title="novel"', self.call(self.ana, "GET", path).text)
        for _ in range(2):  # a double click must not fail
            self.assertEqual(self.call(self.ana, "POST", f"/entries/{novel}/delete").location, path)
        self.assertEqual(self.removed_rows(), [0, 1])
        page = self.call(self.ana, "GET", path).text
        self.assertIn("Removed.", page)
        self.assertIn(f'name="entry_id" value="{novel}"', page)
        self.assertNotIn(f"/entries/{novel}/delete", page)
        self.assertIn("of 2 entries", page)
        self.assertNotIn("Undo", self.call(self.ana, "GET", path).text)  # shown once

        response = self.undo(self.ana, entry_id=novel, back_to="series")
        self.assertEqual(response.location, path)
        page = self.call(self.ana, "GET", path).text
        self.assertIn("of 3 entries", page)
        self.assertNotIn("Undo", page)

    def test_removing_updates_the_average(self):
        book = Entry.query.filter_by(collection_id=self.dune, type="book").one().id
        self.assertIn("Score 8.7", self.call(self.ana, "GET", "/library?tab=western").text)
        self.call(self.ana, "POST", f"/entries/{book}/delete")
        self.assertIn("Score 9.0", self.call(self.ana, "GET", "/library?tab=western").text)
        self.undo(self.ana, entry_id=book)
        self.assertIn("Score 8.7", self.call(self.ana, "GET", "/library?tab=western").text)

    def test_remove_series_and_undo(self):
        path = f"/collections/{self.dune}"
        page = self.call(self.ana, "GET", "/library").text
        self.assertRegex(page, rf'data-remove-url="{path}/delete"\s+data-series="Dune"\s+data-entry-count="3"')
        self.assertIn("3 arcs", page)
        self.assertEqual(self.call(self.ana, "POST", f"{path}/delete").location, "/library")
        page = self.call(self.ana, "GET", "/library").text
        self.assertIn(f'name="collection_id" value="{self.dune}"', page)
        self.assertNotIn('data-name="Dune"', page)
        self.assertIn("All <small>2<", page)
        self.assertIn("2 arcs", page)
        self.assertEqual(self.removed_rows(), [1, 0])
        self.assertEqual(self.undo(self.ana, collection_id=self.dune).location, "/library")
        self.assertIn("3 of 3 entries rated", self.call(self.ana, "GET", "/library").text)

    def test_remove_selected_series_and_undo(self):
        path, both = "/collections/delete", {"collection_id": [self.dune, self.berserk]}
        bobs = Collection.query.filter_by(name="Bob's series").one().id
        self.assertEqual(self.call(self.ana, "POST", path).status_code, 400)
        mixed = {"collection_id": [self.dune, bobs]}
        self.assertEqual(self.call(self.ana, "POST", path, data=mixed).status_code, 404)
        self.assertTrue(self.call(app.test_client(), "POST", path, data=both).location.startswith("/login"))
        self.assertEqual(self.removed_rows(), [0, 0])
        self.assertEqual(self.call(self.ana, "POST", path, data=both).location, "/library")
        page = self.call(self.ana, "GET", "/library").text
        self.assertEqual(re.findall('data-name="(.*?)"', page), ["The Apothecary Diaries"])
        for id in both["collection_id"]:
            self.assertIn(f'type="hidden" name="collection_id" value="{id}"', page)
        self.undo(self.ana, **both)
        self.assertEqual(self.removed_rows(), [0, 0])

    def test_last_entry_offers_to_remove_the_series(self):
        entry = Entry.query.filter_by(collection_id=self.berserk).one().id
        path = f"/collections/{self.berserk}"
        page = self.call(self.ana, "GET", path).text
        self.assertIn(f'data-remove-series-url="{path}/delete"', page)
        self.assertNotIn("data-remove-series-url", self.call(self.ana, "GET", f"/collections/{self.dune}").text)
        self.call(self.ana, "POST", f"/entries/{entry}/delete")  # keep the empty series
        self.assertIn("0 of 0 entries rated", self.call(self.ana, "GET", "/library").text)
        self.assertEqual(self.call(self.ana, "GET", path).status_code, 200)

    def test_only_the_owner_can_remove_or_undo(self):
        entry = Entry.query.filter_by(collection_id=self.berserk).one().id
        visitor = app.test_client()
        for path in (f"/entries/{entry}/delete", f"/collections/{self.berserk}/delete"):
            self.assertEqual(self.call(self.bob, "POST", path).status_code, 404)
            self.assertEqual(self.call(self.ana, "GET", path).status_code, 405)
            self.assertTrue(self.call(visitor, "POST", path).location.startswith("/login"))
        self.assertEqual(self.removed_rows(), [0, 0])
        self.call(self.ana, "POST", f"/entries/{entry}/delete")
        self.call(self.ana, "POST", f"/collections/{self.berserk}/delete")
        for data in ({"entry_id": entry}, {"collection_id": self.berserk}):
            self.assertEqual(self.undo(self.bob, **data).status_code, 404)
            self.assertTrue(self.undo(visitor, **data).location.startswith("/login"))
        self.assertEqual(self.undo(self.ana).status_code, 400)
        self.assertEqual(self.removed_rows(), [1, 1])
