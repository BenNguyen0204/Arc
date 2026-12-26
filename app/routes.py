import re
from datetime import datetime, timezone

from flask import abort, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app import anilist, app
from app.models import Collection, Entry, EntryGenre, User, db


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("discover"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
            error = "Use 3 to 30 letters, numbers, dots, dashes or underscores for the username."
        elif len(password) < 8:
            error = "Use a password of at least 8 characters."
        else:
            user = User(username=username, password_hash=generate_password_hash(password))
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                error = "That username is taken. Choose another, or log in if it's yours."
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
        user = User.query.filter(
            db.func.lower(User.username) == request.form.get("username", "").strip().lower()
        ).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user)
            return redirect(url_for("discover"))
        error = "Wrong username or password."
    return render_template("login.html", error=error), 401 if error else 200


@app.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("login"))


# One line per tab: address, label, a function that takes a genre (or None) and returns
# (rows, updated_at, ok) as described in anilist.top_anime, and one that returns the genres.
DISCOVER_TABS = {
    "anime": ("Top anime", anilist.top_anime, anilist.anime_genres),
}


@app.get("/")
def discover():
    tab = request.args.get("tab", "anime")
    if tab not in DISCOVER_TABS:
        abort(404)
    _, get_rows, get_genres = DISCOVER_TABS[tab]
    genres = get_genres()
    genre = request.args.get("genre") or None
    # Only real genres, so made-up addresses can't fill the cache.
    if genre and genres and genre not in genres:
        abort(404)
    return render_template(
        "discover.html", tabs=DISCOVER_TABS, tab=tab, genres=genres, genre=genre, **top_list(*get_rows(genre))
    )


def top_list(rows, updated_at, ok):
    """What _top_list.html needs to show a list."""
    hours = int((datetime.now(timezone.utc) - updated_at).total_seconds() // 3600) if updated_at else None
    owned = set()
    if current_user.is_authenticated:
        owned = {(e.source, e.external_id) for e in my_entries()}
    return {"rows": rows, "hours": hours, "ok": ok, "owned": owned}


FAVOURITE_GENRE = db.text("""
    SELECT entry_genres.genre, AVG(entries.rating) AS average, COUNT(*) AS entry_count
    FROM entry_genres
    JOIN entries ON entries.id = entry_genres.entry_id
    JOIN collections ON collections.id = entries.collection_id
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
      AND entries.deleted_at IS NULL
      AND entries.rating IS NOT NULL
    GROUP BY entry_genres.genre
    HAVING COUNT(*) >= 3
    ORDER BY average DESC, entry_count DESC, entry_genres.genre
    LIMIT 1
""")

MOST_COMMON_GENRE = db.text("""
    SELECT entry_genres.genre, COUNT(*) AS entry_count
    FROM entry_genres
    JOIN entries ON entries.id = entry_genres.entry_id
    JOIN collections ON collections.id = entries.collection_id
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
      AND entries.deleted_at IS NULL
    GROUP BY entry_genres.genre
    ORDER BY entry_count DESC, entry_genres.genre
    LIMIT 1
""")


def default_genre():
    """Returns (genre, a line explaining why)."""
    user = {"user_id": current_user.id}
    row = db.session.execute(FAVOURITE_GENRE, user).first()
    if row:
        return row.genre, (
            f"Your favourite genre: {row.genre} (avg {row.average:.1f} over {row.entry_count} rated entries)"
        )
    row = db.session.execute(MOST_COMMON_GENRE, user).first()
    return row.genre if row else "Action", "Your favourite genre: N/A (not enough ratings yet)"


@app.get("/recommend")
def recommend():
    genres = anilist.anime_genres()
    default, reason = default_genre()
    genre = request.args.get("genre") or default
    # Only real genres, so made-up addresses can't fill the cache.
    if genres and genre not in genres:
        abort(404)
    owned = {e.external_id for e in my_entries().filter(Entry.source == "anilist")}
    rows, ok = anilist.recommendations(genre, owned)
    page = make_response(render_template(
        "recommend.html", genres=genres, genre=genre, reason=reason, rows=rows, ok=ok, hours=None, owned=set(),
        empty=f"You've seen all the top {genre} anime. Try another genre.",
    ))
    # Makes the browser's Back button reload the list, so a title you just added is gone.
    page.headers["Cache-Control"] = "no-store"
    return page


@app.get("/releases")
def releases():
    return render_template("releases.html")


# Entry types in the order pages show them.
TYPES = {
    "anime": "Anime", "tv": "TV series", "movie": "Films", "manga": "Manga", "novel": "Light novel", "book": "Books",
}

LIBRARY_TABS = {"all": "All", "anime": "Anime & manga", "western": "Films & books"}

# AVG and COUNT skip empty ratings, so unrated entries never pull a score down.
AVERAGE = db.func.avg(Entry.rating)
ENTRY_COUNT = db.func.count(Entry.id)
SORT_NAME = db.func.lower(db.case(
    (Collection.name.ilike("the %"), db.func.substr(Collection.name, 5)), else_=Collection.name
))

# One line per sort: address, label, the note under the list, the order.
LIBRARY_SORTS = {
    "rating": ("Top rated", "Top rated first.", (AVERAGE.desc().nulls_last(), SORT_NAME)),
    "name": ("A to Z", "Sorted by title.", (SORT_NAME,)),
    "entries": ("Most entries", "Most entries first.", (ENTRY_COUNT.desc(), AVERAGE.desc().nulls_last(), SORT_NAME)),
    "recent": ("Recent", "Newest first.", (Collection.created_at.desc(),)),
}


def my_series():
    """Rows of (Collection, average or None, entry_count, rated_count)."""
    return (
        db.session.query(
            Collection,
            AVERAGE.label("average"),
            ENTRY_COUNT.label("entry_count"),
            db.func.count(Entry.rating).label("rated_count"),
        )
        .outerjoin(Entry, db.and_(Entry.collection_id == Collection.id, Entry.deleted_at.is_(None)))
        .filter(Collection.user_id == current_user.id, Collection.deleted_at.is_(None))
        .group_by(Collection.id)
    )


@app.get("/library")
def library():
    tab = request.args.get("tab", "all")
    sort = request.args.get("sort", "rating")
    if tab not in LIBRARY_TABS or sort not in LIBRARY_SORTS:
        abort(404)
    _, sort_note, order = LIBRARY_SORTS[sort]
    rows = my_series().order_by(*order, Collection.id.desc()).all()
    counts = {key: sum(key in ("all", row.Collection.category) for row in rows) for key in LIBRARY_TABS}
    held = {tuple(pair) for pair in my_entries().with_entities(Entry.collection_id, Entry.type).distinct()}
    kinds = {
        row.Collection.id: ", ".join(label for type, label in TYPES.items() if (row.Collection.id, type) in held)
        for row in rows
    }
    return render_template(
        "library.html", tabs=LIBRARY_TABS, tab=tab, counts=counts, sorts=LIBRARY_SORTS, sort=sort, sort_note=sort_note,
        rows=[row for row in rows if tab in ("all", row.Collection.category)], kinds=kinds,
        q=request.args.get("q", ""),
        new_ids=set(),  # placeholder: ids of series with news, filled in once the Releases feed exists
    )


@app.get("/collections/<int:collection_id>")
def series(collection_id):
    row = my_series().filter(Collection.id == collection_id).first_or_404()
    entries = my_entries().filter(Entry.collection_id == collection_id).order_by(Entry.id).all()
    groups = [(type, label, [e for e in entries if e.type == type]) for type, label in TYPES.items()]
    return render_template("series.html", row=row, groups=[group for group in groups if group[2]])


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
        cover_url=title["cover_url"],  # for manga and light novels AniList uses the volume 1 cover
        status="Plan to watch" if title["type"] in ("anime", "movie") else "Plan to read",
        genres=[EntryGenre(genre=genre) for genre in title["genres"]],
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
