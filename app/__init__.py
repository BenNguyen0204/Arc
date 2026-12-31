"""Creates the app and decides who can see what. The pages are in routes.py."""
import os

from dotenv import load_dotenv
from flask import Flask, request
from flask_login import LoginManager, current_user

from app.models import User, db

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
# Stops other websites from sending forms as the logged-in user.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Render sets RENDER and always uses https. Locally there is only http, where a secure cookie would block logging in.
app.config["SESSION_COOKIE_SECURE"] = "RENDER" in os.environ
db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = None


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.url_defaults
def add_file_version(endpoint, values):
    # The address of a CSS or JS file changes when the file does, so phones never keep an old one after a deploy.
    if endpoint == "static":
        values["v"] = int(os.path.getmtime(os.path.join(app.static_folder, values["filename"])))


@app.before_request
def start_news_check():
    # On the first visit, not on import: the scripts and the tests import the app too.
    if os.environ.get("NEWS_JOB") != "off":
        news.start_hourly_check()


@app.before_request
def require_login():
    # Every page is private unless listed here, so a new page can't be left open by mistake.
    if request.endpoint not in ("discover", "releases", "login", "signup", "static") and not current_user.is_authenticated:
        return login_manager.unauthorized()


from app import news, routes  # noqa: E402,F401 - must come last, because routes.py needs `app`
