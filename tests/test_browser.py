"""Clicks through the pages in a real browser. Skipped if playwright-cli isn't installed (npm install -g @playwright/cli)."""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from werkzeug.serving import WSGIRequestHandler, make_server

from app import anilist, series
from app.models import Collection, Entry, db
from tests import app
from tests.test_series import media

CLI = shutil.which("playwright-cli")
# Number 1 has the best score. Every second series is Drama.
MEDIA = {n: media(n, f"Series {n}", 100 - n, genres=("Action",) if n % 2 else ("Action", "Drama")) for n in range(1, 61)}
HELPERS = """
  const row = (n) => page.locator("li, .library-row").filter({ hasText: new RegExp(`Series ${n}(?!\\d)`) }).first();
  const top = async (n) => Math.round((await row(n).boundingBox()).y);
  const toast = page.locator(".toast");
  const check = (ok, text) => { if (!ok) throw new Error("FAILED: " + text); };
  const near = (a, b, text) => check(Math.abs(a - b) <= 2, `${text}: ${a} and ${b}`);
  const same = (a, b, text) => check(a === b, `${text}: ${a} and ${b}`);
  await page.evaluate(() => sessionStorage.clear());
"""


class Quiet(WSGIRequestHandler):
    def log(self, *args):
        pass


def fake_fetch(query, ids=None, popularity=None, page=1):
    found = [MEDIA[id] for id in ids if id in MEDIA] if ids is not None else list(MEDIA.values())
    return found[(page - 1) * 50:page * 50]


@unittest.skipUnless(CLI, "playwright-cli isn't installed")
class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        cls.session = f"-s=arc-{uuid.uuid4().hex[:8]}"
        cls.addClassCleanup(cls.cli, "close")
        cls.cli("open")

    @classmethod
    def cli(cls, *args):
        return subprocess.run([CLI, cls.session, *args], cwd=cls.folder, capture_output=True, text=True,
                              encoding="utf-8", timeout=90).stdout

    def setUp(self):
        context = app.app_context()
        context.push()
        db.create_all()
        self.addCleanup(context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.fetch = self.enterContext(patch("app.anilist._fetch", side_effect=fake_fetch))
        self.enterContext(patch("app.anilist.anime_genres", return_value=["Action", "Drama"]))
        with app.app_context():
            series.refresh()
        one_at_a_time = threading.Lock()  # the temporary database has a single connection

        def serve(environ, start_response):
            with one_at_a_time:
                return [b"".join(app.wsgi_app(environ, start_response))]

        # Threaded, because browsers open spare connections that would block a simple server.
        server = make_server("127.0.0.1", 0, serve, threaded=True, request_handler=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f"http://127.0.0.1:{server.port}"
        self.run_code("""
          await page.context().clearCookies();
          await page.context().unrouteAll();
          await page.context().route((url) => url.hostname !== "127.0.0.1", (route) => route.abort());
          await page.setViewportSize({ width: 1200, height: 800 });
          await page.goto(ADDRESS + "/signup");
          await page.fill("[name=username]", "ana");
          await page.fill("[name=password]", "correct horse");
          await page.click(".auth button");
          await page.waitForURL(ADDRESS + "/");
        """)

    def run_code(self, code):
        code = f"async (page) => {{ const ADDRESS = {json.dumps(self.address)}; {code}; return 'all good'; }}"
        Path(self.folder, "code.js").write_text(code, encoding="utf-8")
        output = self.cli("run-code", "--filename=code.js")
        self.assertIn("all good", output.split("### Ran")[0], output)

    def mine(self):
        db.session.expire_all()
        return [(e.title, e.status, e.rating, e.progress) for e in Entry.query.join(Collection).filter(
            Entry.deleted_at.is_(None), Collection.deleted_at.is_(None)).order_by(Entry.id)]

    def test_add_in_the_box_keeps_your_place(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/?genre=Action&sort=score");
          await page.evaluate(() => { window.neverReloaded = true; });
          await row(30).scrollIntoViewIfNeeded();
          const before = await top(30);
          const add = row(30).getByRole("button", { name: "Add Series 30 to library" });
          const box = page.locator("#add-box");
          for (const close of [
            () => page.keyboard.press("Escape"), () => page.click("#add-close"), () => page.mouse.click(5, 400),
          ]) {
            await add.click();
            await box.locator("form").waitFor();
            await close();
            await box.waitFor({ state: "hidden" });
            check(await add.evaluate((button) => button === document.activeElement), "focus is back on the button");
          }
          await add.click();
          await box.getByLabel("Status of Series 30").selectOption("Watching");
          await box.getByLabel("Rate Series 30 9 out of 10").click();
          await box.getByLabel("Episode reached, Series 30").fill("4");
          await box.getByRole("button", { name: "Save" }).click();
          await box.waitFor({ state: "hidden" });
          same(await toast.innerText().then((text) => text.replace(/\\s+/g, " ")), "Added Series 30 Undo", "message");
          check(await row(30).getByRole("link", { name: "In library" }).isVisible(), "the row says In library");
          near(await top(30), before, "same place");
          check(await page.evaluate(() => window.neverReloaded), "no reload");
          same(await page.locator(".chips [aria-pressed=true]").first().innerText(), "Action", "genre");
        """)
        self.assertEqual(self.mine(), [("Series 30", "Watching", 9, 4)])

    def test_quick_add_edit_and_undo(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/");
          await row(30).locator(".quick").click();
          await toast.getByRole("button", { name: "Edit" }).click();
          await page.locator("#add-box").getByLabel("Status of Series 30").waitFor();
          await page.keyboard.press("Escape");
        """)
        self.assertEqual(self.mine(), [("Series 30", "Plan to watch", None, 0)])
        self.run_code(HELPERS + """
          await row(31).locator(".quick").click();
          const before = await top(31);
          await toast.getByRole("button", { name: "Undo" }).click();
          await row(31).getByRole("button", { name: "Add Series 31 to library" }).waitFor();
          near(await top(31), before, "same place");
        """)
        self.assertEqual([title for title, *_ in self.mine()], ["Series 30"])

    def test_a_failed_save_keeps_the_box_open(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/recommend");
          await row(5).getByRole("button", { name: "Add Series 5 to library" }).click();
          const save = page.locator("#add-box").getByRole("button", { name: "Save" });
          await save.waitFor();
          await page.context().route("**/add/5", (route) => route.fulfill({ status: 502, body: "" }));
          await save.click();
          await page.locator("#add-box .error").getByText("AniList isn’t answering").waitFor();
          check(await save.isEnabled(), "Save can be pressed again");
          same(await page.locator(".tag").count(), 0, "rows in the library");
          await page.context().unroute("**/add/5");
          await save.click();
          await row(5).getByRole("link", { name: "In library" }).waitFor();
        """)
        self.assertEqual(len(self.mine()), 1)

    def test_back_returns_to_the_same_place(self):
        self.run_code(HELPERS + """
          const address = ADDRESS + "/?tab=anime&genre=Drama&sort=popularity";
          await page.goto(address);
          await row(40).locator(".quick").click();
          const link = row(40).getByRole("link", { name: "In library" });
          await link.waitFor();
          const before = await top(40);
          check(await page.evaluate(() => scrollY) > 500, "far down the page");
          for (const back of [() => page.goBack(), () => page.click("#back")]) {
            await link.click();
            await page.waitForURL("**/collections/*");
            await back();
            await page.waitForURL(address);
            near(await top(40), before, "same place");
            same(await page.locator(".chips [aria-pressed=true]").first().innerText(), "Drama", "genre");
            same(await page.locator(".sorts [aria-current]").innerText(), "Popularity", "sort");
          }
          await page.reload();
          near(await top(40), before, "same place after a reload");
          await page.click("nav a:has-text('Discover')");
          await page.waitForURL(ADDRESS + "/");
          same(await page.evaluate(() => scrollY), 0, "the menu starts at the top");
        """)

    def test_library_keeps_your_place(self):
        with app.app_context():
            user = db.session.execute(db.text("SELECT id FROM users")).scalar()
            for n in range(1, 31):
                collection = Collection(user_id=user, name=f"Series {n}", category="anime", cover_url="/x.jpg")
                db.session.add(collection)
                db.session.flush()
                db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(n), type="anime",
                                     title=f"Series {n}", status="Watching", progress=0))
            db.session.commit()
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/library?sort=recent&q=Series");
          await row(8).scrollIntoViewIfNeeded();
          const before = await top(8);
          await row(8).locator("a").click();
          await page.waitForURL("**/collections/*");
          await page.goBack();
          near(await top(8), before, "same place");
          const count = page.locator("[data-count=all] small");
          await row(8).locator(".menu-button").click();
          await row(8).getByRole("button", { name: "Remove from library" }).click();
          await page.locator("#confirm .danger").click();
          await row(8).waitFor({ state: "hidden" });
          same(await count.innerText(), "29", "count");
          await toast.getByRole("button", { name: "Undo" }).click();
          await row(8).waitFor();
          same(await count.innerText(), "30", "count after Undo");
          near(await top(8), before, "same place after Undo");
        """)
        self.assertEqual(len(self.mine()), 30)
