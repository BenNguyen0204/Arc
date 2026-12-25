import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, abort, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

import anilist
from models import Collection, Entry, User, db

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
# Stops other websites from sending forms as the logged-in user.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = None


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.before_request
def require_login():
    # Every page is private unless listed here, so a new page can't be left open by mistake.
    if request.endpoint not in ("discover", "top", "login", "signup", "static") and not current_user.is_authenticated:
        return login_manager.unauthorized()


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("discover"))
    error = None
    if request.method == "POST":
        name = request.form.get("display_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or len(name) > 50:
            error = "Enter a name of up to 50 characters."
        elif "@" not in email or len(email) > 254:
            error = "Enter a valid email address."
        elif len(password) < 8:
            error = "Use a password of at least 8 characters."
        else:
            user = User(display_name=name, email=email, password_hash=generate_password_hash(password))
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                error = "That email already has an account. Log in instead."
            else:
                login_user(user)
                return redirect(url_for("discover"))
    return render_template("signup.html", error=error), 400 if error else 200


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("discover"))
    error = None
    if request.method == "POST":
        user = User.query.filter_by(email=request.form.get("email", "").strip().lower()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user)
            return redirect(url_for("discover"))
        error = "Wrong email or password."
    return render_template("login.html", error=error), 401 if error else 200


@app.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("login"))


# One line per tab: address, label, and a function that returns (rows, updated_at, ok)
# in the format described in anilist.top_anime.
DISCOVER_TABS = {
    "anime": ("Top anime", anilist.top_anime),
}


@app.get("/")
def discover():
    tab = request.args.get("tab", "anime")
    if tab not in DISCOVER_TABS:
        abort(404)
    return render_template("discover.html", tabs=DISCOVER_TABS, tab=tab, **top_list(*DISCOVER_TABS[tab][1]()))


def top_list(rows, updated_at, ok):
    """What _top_list.html needs to show a list."""
    hours = int((datetime.now(timezone.utc) - updated_at).total_seconds() // 3600) if updated_at else None
    owned = set()
    if current_user.is_authenticated:
        owned = {(e.source, e.external_id) for e in my_entries()}
    return {"rows": rows, "hours": hours, "ok": ok, "owned": owned}


@app.get("/top")
def top():
    return top_page("Top 50 anime", anilist.top_anime, anilist.anime_genres)


def top_page(title, get_rows, get_genres):
    # For movies later: add a route that calls this with that source's two functions.
    genre = request.args.get("genre") or None
    genres = get_genres()
    # Only real genres, so made-up addresses can't fill the cache.
    if genre and genres and genre not in genres:
        abort(404)
    return render_template("top.html", title=title, genre=genre, genres=genres, **top_list(*get_rows(genre)))


@app.get("/releases")
def releases():
    return render_template("releases.html")


@app.get("/library")
def library():
    rows = (
        db.session.query(Collection, db.func.count(Entry.id))
        .outerjoin(Entry, db.and_(Entry.collection_id == Collection.id, Entry.deleted_at.is_(None)))
        .filter(Collection.user_id == current_user.id, Collection.deleted_at.is_(None))
        .group_by(Collection.id)
        .order_by(Collection.created_at.desc())
        .all()
    )
    return render_template("library.html", rows=rows)


def my_entries():
    return Entry.query.join(Collection).filter(
        Collection.user_id == current_user.id, Collection.deleted_at.is_(None), Entry.deleted_at.is_(None)
    )


def lock_user():
    # Makes a double click wait its turn, so it can't add the same title twice.
    User.query.filter_by(id=current_user.id).with_for_update().one()


def new_entry(collection, title):
    return Entry(
        collection_id=collection.id,
        source=title["source"],
        external_id=title["external_id"],
        type=title["type"],
        title=title["title"],
        cover_url=title["cover_url"],
        status="Plan to watch" if title["type"] in ("anime", "movie") else "Plan to read",
    )


@app.get("/add")
def add():
    q = request.args.get("q", "").strip()
    results, error = [], None
    if q:
        try:
            results = anilist.search(q)
        except anilist.AniListError:
            error = "AniList isn't answering right now. Try again in a minute."
    return render_template("add.html", q=q, results=results, error=error), 502 if error else 200


@app.post("/collections")
def create_collection():
    external_id = request.form.get("external_id", type=int)
    if external_id is None or not 0 < external_id < 2**31:
        abort(400)
    try:
        titles = anilist.series(external_id)
    except anilist.AniListError:
        error = "AniList isn't answering right now, so nothing was added. Try again in a minute."
        return render_template("add.html", q="", results=[], error=error), 502
    title = next((t for t in titles if t["external_id"] == str(external_id)), None)
    if title is None:
        abort(404)
    lock_user()
    entry = my_entries().filter(Entry.source == "anilist", Entry.external_id == title["external_id"]).first()
    if entry:
        collection_id = entry.collection_id
    else:
        collection = Collection(
            user_id=current_user.id,
            name=title["title"],
            category="anime",
            cover_url=title["cover_url"],
            cover_color=title["cover_color"],
        )
        db.session.add(collection)
        db.session.flush()  # gives the collection its id
        db.session.add(new_entry(collection, title))
        collection_id = collection.id
    db.session.commit()
    return redirect(url_for("pick_entries", collection_id=collection_id))


@app.route("/collections/<int:collection_id>/add", methods=["GET", "POST"])
def pick_entries(collection_id):
    collection = Collection.query.filter_by(
        id=collection_id, user_id=current_user.id, deleted_at=None
    ).first_or_404()
    first = my_entries().filter(
        Entry.collection_id == collection.id, Entry.source == "anilist"
    ).order_by(Entry.id).first_or_404()
    titles, error = [], None
    try:
        titles = anilist.series(first.external_id)
    except anilist.AniListError:
        error = "AniList isn't answering right now. Reload this page in a minute."
    if request.method == "POST" and not error:
        lock_user()
    owned = {e.external_id for e in my_entries().filter(Entry.source == "anilist")}
    if request.method == "POST" and not error:
        picked = set(request.form.getlist("external_id")) - owned
        db.session.add_all(new_entry(collection, t) for t in titles if t["external_id"] in picked)
        db.session.commit()
        return redirect(url_for("library"))
    return render_template(
        "pick_entries.html", collection=collection, titles=titles, owned=owned, error=error
    ), 502 if error else 200


@app.get("/profile")
def profile():
    return render_template("profile.html")
