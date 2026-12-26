"""Uses a temporary in-memory database and a fake MangaDex."""
import unittest
from unittest.mock import patch

from app import anilist, mangadex
from app.models import db
from tests import app


def title(id, **values):
    return {"external_id": id, "title": "Frieren", "type": "manga", "released": True, "latest_released": None, **values}


def fake_get(path):
    if path.startswith("/manga?"):
        return {"data": [{"id": "wrong", "attributes": {"links": {"al": "9"}}}, {"id": "none", "attributes": {"links": None}},
                         {"id": "right", "attributes": {"links": {"al": "1"}}}]}
    if path == "/manga/wrong/aggregate":
        return {"volumes": []}
    return {"volumes": {"1": {"chapters": [{"chapter": "0"}, {"chapter": "9"}]},
                        "none": {"chapters": {"145.5": {"chapter": "145.5"}, "none": {"chapter": "none"}}}}}


class MangaDexTest(unittest.TestCase):
    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.get = self.enterContext(patch("app.mangadex._get", side_effect=fake_get))

    def chapters(self, *titles):
        mangadex.add_chapters_out(titles)
        return [t.get("chapters_out") for t in titles]

    def test_chapters_out(self):
        self.assertEqual(self.chapters(title("1"), title("9"), title("5")), [145, None, None])
        calls = self.get.call_count
        self.assertEqual(self.chapters(title("1"), title("5")), [145, None])  # saved, even "unknown"
        self.assertEqual(self.get.call_count, calls)

    def test_only_ongoing_manga_are_looked_up(self):
        self.assertEqual(self.chapters(title("1", latest_released=232), title("1", type="anime"),
                                       title("1", released=False)), [232, None, None])
        self.get.assert_not_called()

    def test_failure_is_quiet_and_tried_once(self):
        self.get.side_effect = anilist.AniListError
        self.assertEqual(self.chapters(title("1"), title("9"), title("5", latest_released=3)), [None, None, 3])
        self.assertEqual(self.get.call_count, 1)

    def test_date_text(self):
        for date, text in (((2027, 10, None), "Oct 2027"), ((2026, 1, 16), "16 Jan 2026"), ((2027, None, None), "2027"),
                           ((None, None, None), None)):
            self.assertEqual(anilist._date_text(dict(zip(("year", "month", "day"), date))), text)
