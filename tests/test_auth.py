"""Uses a temporary in-memory database, never the real one."""
import re
import unittest

from app.models import User, db
from tests import app

ANA = {"username": "Ana", "password": "correct horse"}


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.context = app.app_context()
        self.context.push()
        db.create_all()
        self.addCleanup(self.context.pop)
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)

    # Flask-Login caches the user on the app context, so give each request its own.
    def call(self, client, method, path, **kwargs):
        with app.app_context():
            return client.open(path, method=method, **kwargs)

    def test_pages_need_login(self):
        client = app.test_client()
        for path in ("/library", "/profile"):
            response = self.call(client, "GET", path)
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.location.startswith("/login"))

    def test_css_and_js_links_have_a_version(self):
        links = re.findall(r'(?:href|src)="(/static/[^"]+)"', self.call(app.test_client(), "GET", "/login").text)
        self.assertTrue(links)
        for link in links:
            self.assertRegex(link, r"\?v=\d+$")
            with self.call(app.test_client(), "GET", link) as response:
                self.assertEqual(response.status_code, 200)

    def test_signup_logout_login(self):
        client = app.test_client()
        self.assertEqual(self.call(client, "POST", "/signup", data=ANA).location, "/")
        user = User.query.one()
        self.assertEqual(user.username, "Ana")
        self.assertNotIn(ANA["password"], user.password_hash)
        for path in ("/releases", "/library", "/profile"):
            self.assertIn("Ana", self.call(client, "GET", path).text)

        self.call(client, "POST", "/logout")
        self.assertEqual(self.call(client, "GET", "/library").status_code, 302)

        wrong = {**ANA, "password": "wrong password"}
        self.assertEqual(self.call(client, "POST", "/login", data=wrong).status_code, 401)
        self.assertEqual(self.call(client, "GET", "/library").status_code, 302)
        self.assertEqual(self.call(client, "POST", "/login", data={**ANA, "username": "ana"}).location, "/")
        self.assertEqual(self.call(client, "GET", "/library").status_code, 200)

    def test_signup_rejects_bad_input(self):
        self.call(app.test_client(), "POST", "/signup", data=ANA)
        for change in ({}, {"username": "ANA"}, {"username": "bo"}, {"username": "b b b"},
                       {"username": "bob", "password": "short"}):
            response = self.call(app.test_client(), "POST", "/signup", data={**ANA, **change})
            self.assertEqual(response.status_code, 400, change)
        self.assertEqual(User.query.count(), 1)
