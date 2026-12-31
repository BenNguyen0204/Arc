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
from app.models import Collection, Entry, GenreList, HiddenSeries, Series, SeriesPart, db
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
  const add = async (n) => {
    await row(n).getByRole("button", { name: `Add Series ${n} to library` }).click();
    await page.locator("#add-box").getByRole("button", { name: "Save" }).click();
    await row(n).getByRole("link", { name: "In library" }).waitFor();
  };
  await page.evaluate(() => sessionStorage.clear());
"""


class Quiet(WSGIRequestHandler):
    def log(self, *args):
        pass


def fake_fetch(query, ids=None, popularity=None, page=1, genres=None):
    found = [MEDIA[id] for id in ids if id in MEDIA] if ids is not None else [
        m for m in MEDIA.values() if m["popularity"] > popularity and (not genres or genres[0] in m["genres"])]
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
          const button = row(30).getByRole("button", { name: "Add Series 30 to library" });
          const box = page.locator("#add-box");
          for (const close of [
            () => page.keyboard.press("Escape"), () => page.click("#add-close"), () => page.mouse.click(5, 400),
          ]) {
            await button.click();
            await box.locator("form").waitFor();
            await close();
            await box.waitFor({ state: "hidden" });
            check(await button.evaluate((element) => element === document.activeElement), "focus is back on the button");
          }
          await button.click();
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

    def test_undo_takes_it_out_again(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/");
          await add(31);
          const before = await top(31);
          await toast.getByRole("button", { name: "Undo" }).click();
          await row(31).getByRole("button", { name: "Add Series 31 to library" }).waitFor();
          near(await top(31), before, "same place");
        """)
        self.assertEqual(self.mine(), [])

    def test_a_series_that_leaves_the_list_is_replaced(self):
        self.run_code(HELPERS + """
          const names = () => page.locator(".cards li:visible > span").evaluateAll((all) => all.map((one) => one.firstChild.textContent.trim()));
          const ranks = () => page.locator(".cards li:visible .rank").allInnerTexts();
          const settled = (text) => page.waitForFunction(([last, count]) => {
            const shown = [...document.querySelectorAll(".cards li")].filter((one) => !one.hidden);
            return shown.length === count && shown.at(-1).textContent.includes(last);
          }, text, { timeout: 5000 });
          const inOrder = async (count) => same((await ranks()).join(), Array.from({ length: count }, (_, i) => i + 1).join(), "ranks");
          await page.goto(ADDRESS + "/?hide=1");
          await page.evaluate(() => { window.neverReloaded = true; });
          await row(10).evaluate((one) => one.scrollIntoView({ block: "center" }));
          const [original, scroll, place] = [(await names()).join(), await page.evaluate(() => scrollY), await top(10)];
          const leaves = {
            add: () => row(10).getByRole("button", { name: "Add Series 10 to library" }).click()
              .then(() => page.locator("#add-box").getByRole("button", { name: "Save" }).click()),
            skip: () => row(10).getByRole("button", { name: "Not interested" }).click(),
          };
          for (const [name, leave] of Object.entries(leaves)) {
            await leave();
            await settled(["Series 51", 50]);
            check(!(await names()).includes("Series 10"), name + ": 10 is gone");
            await inOrder(50);
            same(await page.evaluate(() => scrollY), scroll, name + ": scroll");
            near(await top(11), place, name + ": 11 moved up");
            await toast.getByRole("button", { name: "Undo" }).click();
            await settled(["Series 50", 50]);
            same((await names()).join(), original, name + ": the original list");
            await inOrder(50);
            near(await top(10), place, name + ": 10 is back in its place");
          }
          // Rows that came in work too, and the list keeps its length.
          await leaves.skip();
          await settled(["Series 51", 50]);
          await row(51).getByRole("button", { name: "Not interested" }).click();
          await settled(["Series 52", 50]);
          await row(52).getByRole("button", { name: "Add Series 52 to library" }).click();
          await page.locator("#add-box").getByRole("button", { name: "Save" }).click();
          await settled(["Series 53", 50]);
          check(await page.evaluate(() => window.neverReloaded), "no reload");
          // Only 30 series are Drama, so nothing is left to come in. Two of them are gone already.
          await page.goto(ADDRESS + "/?hide=1&genre=Drama");
          same((await names()).length, 28, "Drama");
          await row(2).getByRole("button", { name: "Not interested" }).click();
          await settled(["Series 60", 27]);
          await inOrder(27);
        """)
        self.assertEqual([title for title, *_ in self.mine()], ["Series 52"])

    def test_a_short_genre_fills_up_without_a_reload(self):
        # Only the first 9 even ones are saved. The job runs when the test says so, and its first try fails.
        with app.app_context():
            for table in (SeriesPart, Series):
                db.session.execute(db.delete(table).where(table.root_id > 18))
            db.session.execute(db.delete(GenreList))
            db.session.commit()
        self.fetch.side_effect = [anilist.AniListError]
        jobs = []
        self.enterContext(patch("app.series.run_in_background", side_effect=lambda job, *args: jobs.append((job, args))))
        self.enterContext(patch("app.anilist.time.sleep"))
        self.enterContext(patch.dict("app.series._failed", clear=True))
        self.addCleanup(series._loading.clear)
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/?genre=Drama");
          same(await page.locator(".cards li").count(), 9, "saved ones show right away");
          same(await page.locator(".more").innerText(), "Loading more…", "the line below");
        """)
        job, args = jobs.pop()
        with self.assertLogs(app.logger, "WARNING"):
            job(*args)
        self.run_code(HELPERS + """
          await page.getByText("Showing 9 series. More will load later.").waitFor();
        """)
        self.fetch.side_effect = fake_fetch
        series._failed.clear()
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/?genre=Drama&hide=1");
          await page.evaluate(() => { window.neverReloaded = true; });
          same(await page.locator(".more").innerText(), "Loading more…", "the line below");
        """)
        job, args = jobs.pop()
        job(*args)
        self.run_code(HELPERS + """
          await row(60).waitFor();
          same(await page.locator(".cards li").count(), 30, "all of them");
          same((await page.locator(".cards .rank").allInnerTexts()).join(), Array.from({ length: 30 }, (_, i) => i + 1).join(), "ranks");
          check(await page.locator(".more").isHidden(), "the line is gone");
          check(await page.evaluate(() => window.neverReloaded), "no reload");
        """)

    def test_unhide_in_the_box_on_profile(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/");
          for (const n of [1, 2]) {
            const saved = page.waitForResponse("**/hidden-series/*");
            await row(n).getByRole("button", { name: "Not interested" }).click();
            await saved;
          }
          await page.goto(ADDRESS + "/profile");
          const box = page.locator("#hidden-dialog");
          const open = page.locator("#show-hidden");
          check(!(await page.getByText("Series 1", { exact: true }).isVisible()), "only the button at first");
          same(await open.innerText(), "Hidden series (2)", "button");
          await open.click();
          same(await box.locator("li").count(), 2, "rows");
          await page.context().route("**/hidden-series/*", (route) => route.abort());
          await box.getByRole("button", { name: "Unhide Series 1" }).click();
          await box.getByText("Couldn’t save that").waitFor();
          same(await box.locator("li").count(), 2, "rows after a failed save");
          await page.context().unroute("**/hidden-series/*");
          await box.getByRole("button", { name: "Unhide Series 1" }).click();
          await box.getByText("Series 1", { exact: true }).waitFor({ state: "detached" });
          check(await box.isVisible(), "the box stays open");
          await box.getByRole("button", { name: "Unhide Series 2" }).click();
          await box.getByText("show up here").waitFor();
          await box.getByRole("button", { name: "Close" }).click();
          same(await open.innerText(), "Hidden series (0)", "button");
        """)
        self.assertEqual(HiddenSeries.query.count(), 0)

    def test_a_failed_save_keeps_the_box_open(self):
        self.run_code(HELPERS + """
          await page.goto(ADDRESS + "/");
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
          await add(40);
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

    def test_charts_open_a_filtered_library(self):
        with app.app_context():
            user = db.session.execute(db.text("SELECT id FROM users")).scalar()
            for n, type, rating in ((1, "anime", 10), (2, "movie", 10), (3, "anime", 1), (4, "movie", 6)):
                collection = Collection(user_id=user, name=f"Series {n}", category="anime", cover_url="/x.jpg")
                db.session.add(collection)
                db.session.flush()
                db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(n), type=type,
                                     title=f"Series {n}: Season 1", status="Completed", rating=rating, progress=0))
            db.session.commit()
        self.run_code(HELPERS + """
          const tip = (link) => link.evaluate((one) => getComputedStyle(one, "::after").content);
          const names = () => page.locator(".library-row:visible").evaluateAll((all) => all.map((one) => one.dataset.name).join());
          await page.goto(ADDRESS + "/profile");
          const bar = page.getByRole("link", { name: "2 entries rated 10" });
          same(await tip(bar), "none", "no tooltip at first");
          await bar.hover();
          same(await tip(bar), '"2 entries rated 10 — click to see them"', "tooltip on hover");
          same(await bar.evaluate((one) => getComputedStyle(one).cursor), "pointer", "cursor");
          same(await page.locator(".bars a").count(), 3, "bars with entries");
          await page.setViewportSize({ width: 360, height: 700 });
          for (const link of await page.locator(".bars a, .legend a").all()) {
            await link.hover();
            check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "tooltip fits on a phone");
          }
          await page.setViewportSize({ width: 1200, height: 800 });
          await page.locator("body").press("Tab");
          await page.locator(".bars a").nth(1).focus();
          await page.keyboard.press("Tab");
          check((await tip(bar)).includes("2 entries rated 10"), "tooltip on focus");
          await page.keyboard.press("Enter");
          await page.waitForURL(ADDRESS + "/library?rating=10");
          same(await names(), "Series 1,Series 2", "rated 10");
          await page.fill("#library-q", "Series 2");
          same(await names(), "Series 2", "search inside the filter");
          same(await page.locator("#match-count").innerText(), "1 entry", "count follows the search");
          await page.getByRole("link", { name: "A to Z" }).click();
          await page.waitForURL("**/library?*sort=name*");
          same(await names(), "Series 2", "sorting keeps the filter and search");
          await page.locator(".filter").click();
          await page.fill("#library-q", "");
          same(await names(), "Series 1,Series 2,Series 3,Series 4", "cleared");
          await page.goto(ADDRESS + "/profile");
          await page.locator(".stack a").nth(1).click();
          await page.waitForURL(ADDRESS + "/library?type=film");
          same((await names()).split(",").sort().join(), "Series 2,Series 4", "films");
        """)

    def test_genre_chips_in_library(self):
        with app.app_context():
            user = db.session.execute(db.text("SELECT id FROM users")).scalar()
            for n in range(1, 5):  # 2 and 4 are also Drama
                collection = Collection(user_id=user, name=f"Series {n}", category="anime", cover_url="/x.jpg")
                db.session.add(collection)
                db.session.flush()
                db.session.add(Entry(collection_id=collection.id, source="anilist", external_id=str(n), type="anime",
                                     title=f"Series {n}", status="Completed", rating=10 if n == 4 else 5, progress=0))
            db.session.commit()
        self.run_code(HELPERS + """
          const names = () => page.locator(".library-row:visible").evaluateAll((all) => all.map((one) => one.dataset.name).sort().join());
          const chip = (name) => page.getByRole("group", { name: "Genre" }).getByRole("link", { name });
          await page.goto(ADDRESS + "/library");
          same(await chip("Action").innerText(), "Action 4", "chip");
          await page.fill("#library-q", "series");
          await chip("Drama").click();
          await page.waitForURL("**/library?*genre=drama*");
          same(await names(), "Series 2,Series 4", "Drama");
          await chip("Action").click();
          await page.waitForURL("**/library?*genre=action,drama*");
          same(await names(), "Series 2,Series 4", "both");
          same(await page.inputValue("#library-q"), "series", "the search stays");
          await page.reload();
          same(await names(), "Series 2,Series 4", "after a reload");
          await row(4).locator(".menu-button").click();
          await row(4).getByRole("button", { name: "Remove from library" }).click();
          await page.locator("#confirm .danger").click();
          await row(4).waitFor({ state: "hidden" });
          same(await chip("Drama").innerText(), "Drama 1", "count after removing");
          await toast.getByRole("button", { name: "Undo" }).click();
          await row(4).waitFor();
          same(await chip("Drama").innerText(), "Drama 2", "count after Undo");
          await chip("Action").click();
          await page.waitForURL((url) => url.searchParams.get("genre") === "drama");
          await page.goBack();
          await page.waitForURL((url) => url.searchParams.get("genre") === "action,drama");
          await chip("All").click();
          await page.waitForURL((url) => !url.searchParams.has("genre"));
          same(await names(), "Series 1,Series 2,Series 3,Series 4", "All");
        """)

    def test_menu_on_a_phone(self):
        self.run_code(HELPERS + """
          const menu = page.locator("#menu");
          const button = page.locator(".menu-toggle");
          const focused = (part) => part.evaluate((element) => element === document.activeElement);
          await page.setViewportSize({ width: 375, height: 812 });
          await page.goto(ADDRESS + "/");
          check(await menu.isHidden(), "the menu starts hidden");
          const bar = await page.locator(".topbar").boundingBox();
          check((await page.locator(".glance .search").boundingBox()).y >= bar.y + bar.height, "search is below the top bar");
          for (const close of [
            () => page.keyboard.press("Escape"), () => button.click(), () => page.mouse.click(360, 500),
          ]) {
            await button.click();
            await menu.waitFor();
            same(await button.getAttribute("aria-expanded"), "true", "aria-expanded when open");
            same(await button.getAttribute("aria-label"), "Close menu", "label when open");
            check(await button.locator(".cross").isVisible(), "the icon is an X");
            check(await focused(menu.locator("a:visible").first()), "focus is in the menu");
            await close();
            await menu.waitFor({ state: "hidden" });
            same(await button.getAttribute("aria-expanded"), "false", "aria-expanded when closed");
            check(await focused(button), "focus is back on the button");
          }
          await button.click();
          same((await menu.locator("[aria-current=page]").innerText()).trim(), "Discover", "current page");
          await menu.getByRole("link", { name: "Releases" }).click();
          await page.waitForURL("**/releases*");
          check(await menu.isHidden(), "a link closes the menu");
          await page.setViewportSize({ width: 1280, height: 800 });
          check(await menu.isVisible() && await button.isHidden(), "a computer shows the menu, without the button");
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
