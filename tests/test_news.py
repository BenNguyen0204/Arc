"""Uses a temporary in-memory database, a fake AniList and a fake MangaDex."""
import re
import time
import unittest
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import event

from app import anilist, news
from app.models import AnilistCache, Collection, Entry, FeedPost, PostRead, User, db
from tests import app

HOUR = 3600


def media(id, type="ANIME", format="TV", status="FINISHED", sequels=(), date=(2020, None, None), **values):
    return {
        "id": id, "type": type, "format": format, "status": status, "isAdult": False,
        "startDate": dict(zip(("year", "month", "day"), date)), "title": {"romaji": f"Title {id}", "english": None},
        "coverImage": {"large": f"https://img/{id}.jpg", "color": None}, "genres": [],
        "episodes": None, "chapters": None, "volumes": None, "nextAiringEpisode": None,
        "relations": {"edges": [{"relationType": "SEQUEL", "node": {"id": to}} for to in sequels]}, **values,
    }


class NewsTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.media = {
            1: media(1, sequels=[2]),
            2: media(2, status="NOT_YET_RELEASED", date=(2027, 7, None)),
            3: media(3, status="RELEASING", nextAiringEpisode={"episode": 5, "airingAt": int(time.time()) + HOUR}),
            4: media(4, "MANGA", "MANGA", "RELEASING"),
            5: media(5, "MANGA", "NOVEL", volumes=7),
        }
        self.fetch = self.enterContext(patch(
            "app.anilist._fetch", side_effect=lambda query, ids: [self.media[id] for id in ids if id in self.media]
        ))
        self.chapters = self.enterContext(patch("app.mangadex._latest_chapter", return_value=141))
        self.ana, self.bob = self.sign_up("ana"), self.sign_up("bob")

    def sign_up(self, name):
        client = app.test_client()
        self.call(client, "POST", "/signup", data={"username": name, "password": "correct horse"})
        return client

    # Flask-Login and the news are kept on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def check(self):
        with app.app_context():
            return news.check()

    def own(self, id, type="anime", status="Plan to watch", progress=0, name="ana", series=None):
        user = User.query.filter_by(username=name).one()
        collection = db.session.get(Collection, series) if series else Collection(
            user_id=user.id, name=f"Series {id}", category="anime")
        db.session.add(collection)
        db.session.flush()
        db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(id), type=type,
                             title=f"Title {id}", status=status, progress=progress,
                             progress_unit={"manga": "chapter", "novel": "volume"}.get(type, "episode")))
        db.session.commit()
        return collection.id

    def feed(self, client=None, show="all"):
        page = self.call(client or self.ana, "GET", f"/releases?tab=you&show={show}").text
        return [re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", row)).strip()
                for row in re.findall("<article.*?</article>", page, re.S)]

    def unread(self, client=None):
        found = re.search(r'aria-label="(\d+) unseen"', self.call(client or self.ana, "GET", "/profile").text)
        return int(found[1]) if found else 0

    def test_all_kinds(self):
        self.own(1)
        self.own(3, status="Watching", progress=3)
        self.own(4, "manga", "Reading", 136)
        self.own(5, "novel", "Reading", 6)
        self.assertEqual(self.check(), 4)
        feed = " / ".join(self.feed())
        for text in ("New season · just now Title 2 · Starts Jul 2027", "Next episode · just now Episode 5 airs",
                     "New chapters · just now You’re on chapter 136, 5 new", "New volumes · just now You’re on volume 6, 1 new"):
            self.assertIn(text, feed)
        self.assertEqual((len(self.feed(show="out")), len(self.feed(show="upcoming"))), (2, 2))
        self.assertEqual(self.unread(), 4)
        panel = self.call(self.ana, "GET", "/profile").text
        for text in ("Chapter 136 of 141", "5 new", "Volume 6 of 7", "Title 2", "Starts Jul 2027"):
            self.assertIn(text, panel)
        self.assertEqual((self.feed(self.bob), self.unread(self.bob)), ([], 0))

    def test_running_again_adds_nothing_and_follows_changes(self):
        self.own(1)
        self.assertEqual((self.check(), self.check()), (1, 0))
        self.media[2]["startDate"] = {"year": None, "month": None, "day": None}
        AnilistCache.query.delete()
        db.session.commit()
        self.assertEqual(self.check(), 0)
        self.assertIn("Date not announced", self.feed()[0])
        self.media[2]["status"] = "RELEASING"
        AnilistCache.query.delete()
        db.session.commit()
        self.check()
        self.assertIn("Out now", self.feed(show="out")[0])

    def test_a_sequel_that_is_out_or_owned_is_not_news(self):
        series = self.own(1)
        self.own(2, series=series)
        self.assertEqual(self.check(), 0)
        self.own(1, name="bob")
        self.assertEqual(self.check(), 1)
        self.assertEqual((len(self.feed()), len(self.feed(self.bob))), (0, 1))
        self.media[2]["status"] = "FINISHED"
        FeedPost.query.delete()
        AnilistCache.query.delete()
        db.session.commit()
        self.assertEqual(self.check(), 0)

    def test_two_seasons_with_the_same_sequel_give_one_post(self):
        self.media[6] = media(6, format="OVA", sequels=[2])
        self.own(6, series=self.own(1))
        self.check()
        self.assertEqual((len(self.feed()), self.unread()), (1, 1))
        post = news.news_for(User.query.filter_by(username="ana").one().id).posts[0]
        self.call(self.ana, "POST", f"/posts/{post.id}/open")
        self.assertEqual(self.unread(), 0)

    def test_only_what_you_watch_or_read_gives_episodes_and_chapters(self):
        self.own(3)
        self.own(4, "manga", "Completed", 100)
        self.own(5, "novel", "Reading", 7)
        self.assertEqual(self.check(), 0)
        self.chapters.assert_not_called()

    def test_next_episode_is_asked_again_once_it_has_aired(self):
        self.own(3, status="Watching", progress=4)
        self.check()
        calls = self.fetch.call_count
        self.check()
        self.assertEqual(self.fetch.call_count, calls)  # everything came from the cache
        self.media[3]["nextAiringEpisode"] = {"episode": 6, "airingAt": int(time.time()) + 100 * HOUR}
        with patch("app.anilist.time.time", return_value=time.time() + 2 * HOUR):
            self.assertEqual(self.check(), 1)
        db.session.query(FeedPost).filter_by(number=5).update(
            {"release_at": FeedPost.query.filter_by(number=5).one().release_at - timedelta(hours=2)})
        db.session.commit()
        self.assertIn("Episode 5 aired", self.feed(show="out")[0])
        self.assertIn("Episode 6 airs", self.feed(show="upcoming")[0])
        Entry.query.one().progress = 5
        db.session.commit()
        self.assertEqual(len(self.feed()), 1)  # episode 5 has been watched

    def test_newer_chapters_replace_the_old_post(self):
        series = self.own(4, "manga", "Reading", 136)
        self.check()
        self.chapters.return_value = 143
        with patch("app.anilist.MAX_AGE", timedelta(0)):
            self.assertEqual(self.check(), 1)
        self.assertEqual([row for row in self.feed() if "7 new" in row], self.feed())
        self.assertIn("7 new chapters to read", self.call(self.ana, "GET", f"/collections/{series}").text)
        # MangaDex can lag behind, so its count must not stop you from going past it.
        entry = Entry.query.one().id
        self.assertEqual(self.call(self.ana, "POST", f"/entries/{entry}", data={"progress": "145"}).status_code, 200)
        self.assertEqual((self.feed(), self.unread()), ([], 0))

    def test_opening_a_post_marks_it_read_for_you_only(self):
        series = self.own(1)
        self.own(1, name="bob")
        self.check()
        library = self.call(self.ana, "GET", "/library").text
        self.assertIn("<mark>New</mark>", library)
        page = self.call(self.ana, "GET", f"/collections/{series}").text
        for text in ("Title 2 announced", "/releases?tab=you"):
            self.assertIn(text, page)
        path = f"/posts/{FeedPost.query.one().id}/open"
        for _ in range(2):  # a double click is harmless
            self.assertEqual(self.call(self.ana, "POST", path).location, f"/collections/{series}")
        self.assertEqual(PostRead.query.count(), 1)
        self.assertEqual((self.unread(), self.unread(self.bob)), (0, 1))
        self.assertIn('class="title-row scored seen"', self.call(self.ana, "GET", "/releases").text)
        self.assertNotIn("<mark>New</mark>", self.call(self.ana, "GET", "/library").text)

    def see(self, client=None, **data):
        return self.call(client or self.ana, "POST", "/releases/seen", data={"tab": "you", "show": "all"} | data)

    def two_posts(self):
        """Both users have the same two posts. Returns the id of the newest one."""
        for name in ("ana", "bob"):
            self.own(1, name=name)
            self.own(5, "novel", "Reading", 6, name=name)
        self.check()
        return news.news_for(User.query.filter_by(username="ana").one().id).posts[0].id

    def test_tick_and_untick(self):
        id = self.two_posts()
        first, second = self.feed()
        self.assertEqual(self.unread(), 2)
        self.assertEqual(self.see(id=id).text, "1")
        self.assertEqual(self.unread(), 1)
        self.assertIsNotNone(PostRead.query.one().read_at)
        self.assertEqual(self.feed(), [second, first])  # seen ones go below
        self.assertEqual(self.see(id=id).text, "1")  # again is harmless
        self.assertEqual(self.see(id=id, seen="0").text, "2")
        self.assertEqual((self.unread(), self.feed()), (2, [first, second]))

    def test_mark_all_hides_the_badge(self):
        self.two_posts()
        self.assertEqual(self.see(show="out").text, "0")  # the whole tab, whichever pill is open
        page = self.call(self.ana, "GET", "/releases").text
        self.assertRegex(page, 'data-count="0" hidden>')
        self.assertEqual(page.count("title-row scored seen"), 2)

    def test_ticks_are_private(self):
        id = self.two_posts()
        self.see(id=id)
        self.assertEqual((self.unread(), self.unread(self.bob)), (1, 2))
        self.see(self.bob)
        self.see(id=id, seen="0")
        self.assertEqual((self.unread(), self.unread(self.bob)), (2, 0))
        self.own(3, status="Watching", progress=3)
        self.check()
        mine = FeedPost.query.filter_by(kind=news.EPISODE).one().id
        self.assertEqual(self.see(self.bob, id=mine).status_code, 404)
        visitor = app.test_client()
        self.assertTrue(self.see(visitor, id=id).location.startswith("/login"))

    def test_unticking_a_season_covers_its_other_posts(self):
        self.media[6] = media(6, format="OVA", sequels=[2])
        self.own(6, series=self.own(1))
        self.check()
        id = news.news_for(User.query.filter_by(username="ana").one().id).posts[0].id
        self.assertEqual((self.see(id=id).text, self.see(id=id, seen="0").text), ("0", "1"))
        self.assertEqual(PostRead.query.count(), 0)

    def test_badge_stops_at_99(self):
        for id in range(100, 200):
            self.media[id] = media(id, "MANGA", "NOVEL", volumes=1)
            self.own(id, "novel", "Reading")
        self.check()
        self.assertIn('data-count="100">99+</b>', self.call(self.ana, "GET", "/profile").text)

    def test_posts_are_private(self):
        self.own(1)
        self.check()
        path = f"/posts/{FeedPost.query.one().id}/open"
        self.assertEqual(self.call(self.bob, "POST", path).status_code, 404)
        self.assertTrue(self.call(app.test_client(), "POST", path).location.startswith("/login"))
        self.assertEqual(PostRead.query.count(), 0)

    def test_removed_series_have_no_news(self):
        series = self.own(1)
        self.check()
        self.call(self.ana, "POST", f"/collections/{series}/delete")
        self.assertEqual((self.feed(), self.check()), ([], 0))

    def test_writes_are_batched(self):
        for id in range(10, 40):
            self.media[id] = media(id, "MANGA", "NOVEL", volumes=id)
            self.own(id, "novel", "Reading")
        writes = []

        def record(connection, cursor, statement, parameters, context, many):
            if statement.startswith(("INSERT", "UPDATE")):
                self.assertFalse(many)
                writes.append(statement.split()[:3])

        event.listen(db.engine, "before_cursor_execute", record)
        self.addCleanup(event.remove, db.engine, "before_cursor_execute", record)
        self.assertEqual(self.check(), 30)
        self.assertEqual(len(writes), 3, writes)  # anilist_cache, entries, feed_posts

    def test_anilist_failure_changes_nothing(self):
        self.own(1)
        self.fetch.side_effect = anilist.AniListError
        with self.assertRaises(anilist.AniListError):
            self.check()
        with self.assertLogs(app.logger, "WARNING"):
            news._check_quietly()
        self.assertEqual(FeedPost.query.count(), 0)
