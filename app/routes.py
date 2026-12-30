import re
from collections import Counter
from datetime import datetime, timezone

from flask import abort, flash, g, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app import anilist, app, login_manager, mangadex, news
from app import series as series_lists
from app.models import ONGOING, UNITS, Collection, Entry, EntryGenre, Series, User, count_may_lag, db
from app.stats import stats_for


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


# One line per tab: address, label, a function that takes the same as series.top_anime
# and returns (rows, updated_at, ok), and one that returns the genres.
DISCOVER_TABS = {
    "anime": ("Top anime", series_lists.top_anime, anilist.anime_genres),
}


@app.get("/")
def discover():
    tab = request.args.get("tab", "anime")
    if tab not in DISCOVER_TABS:
        abort(404)
    _, get_rows, get_genres = DISCOVER_TABS[tab]
    genres = get_genres()
    genre = request.args.get("genre") or None
    if genre and genres and genre not in genres:
        abort(404)
    sort = request.args.get("sort", "score")
    if sort not in series_lists.SORTS:
        abort(404)
    user_id = current_user.id if current_user.is_authenticated else None
    hide = user_id is not None and "hide" in request.args
    was_loading = series_lists.is_loading(genre)  # before reading the rows, or the last ones could be missed
    rows, updated_at, ok = get_rows(genre, user_id, hide, sort)
    more = "loading" if was_loading else series_lists.load_more(genre, len(rows))
    # Fresh, so a series you just added is marked or gone.
    return fresh_page(
        "discover.html", tabs=DISCOVER_TABS, tab=tab, genres=genres, genre=genre, hide=hide,
        sorts=series_lists.SORTS, sort=sort, back=request.query_string.decode("latin-1"), more=more,
        empty=not_ready() or ("You have all of these already. Try another genre." if hide else None),
        **top_list(rows, updated_at, ok) | {"owned": series_lists.owned_series(user_id) if user_id else {}},
    )


def not_ready():
    """What to say on a new site, while the first list is still being made."""
    return None if series_lists.updated_at() else "The list is being put together. Come back in about 10 minutes."


@app.post("/hidden-series/<int:root_id>")
def hide_series(root_id):
    """Not interested, or with hide=0 shows the series again."""
    if db.session.get(Series, root_id) is None:
        abort(404)
    series_lists.set_hidden(current_user.id, root_id, request.form.get("hide") != "0")
    return "", 204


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

def favourite_genre():
    row = db.session.execute(FAVOURITE_GENRE, {"user_id": current_user.id}).first()
    if not row:
        return "Your favourite genre: N/A (not enough ratings yet)"
    return f"Your favourite genre: {row.genre} (avg {row.average:.1f} over {row.entry_count} rated entries)"


def fresh_page(template, **values):
    """A page the browser's Back button loads again instead of showing an old copy."""
    page = make_response(render_template(template, **values))
    page.headers["Cache-Control"] = "no-store"
    return page


RELEASE_TABS = {"you": "For you", "all": "All releases"}
# One line per pill: address, label, a function that returns (rows, updated_at, ok).
RELEASE_LISTS = {
    "airing": ("Airing this season", anilist.airing_this_season),
    "soon": ("Coming soon", anilist.coming_soon),
}


NEWS_PILLS = {"all": "All", "out": "Out now", "upcoming": "Upcoming"}


@app.template_filter()
def utc_time(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


@app.template_filter()
def ago(moment):
    minutes = int((datetime.now(timezone.utc) - moment.replace(tzinfo=moment.tzinfo or timezone.utc)).total_seconds() // 60)
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if minutes >= size:
            count = minutes // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


@app.template_global()
def my_news():
    """The logged-in user's news. Every page shows some of it, so one request looks it up only once."""
    if "news" not in g:
        g.news = news.news_for(current_user.id)
    return g.news


@app.get("/releases")
def releases():
    has_series = current_user.is_authenticated and current_user.arc_count > 0
    tab = request.args.get("tab", "you" if has_series else "all")
    if tab == "you" and not current_user.is_authenticated:
        return login_manager.unauthorized()
    pills = NEWS_PILLS if tab == "you" else {key: label for key, (label, _) in RELEASE_LISTS.items()}
    show = request.args.get("show", next(iter(pills)))
    if tab not in RELEASE_TABS or show not in pills:
        abort(404)
    page = {"tabs": RELEASE_TABS, "tab": tab, "pills": pills, "show": show}
    if tab == "all":
        _, get_rows = RELEASE_LISTS[show]
        page |= top_list(*get_rows()) | {"now": datetime.now(timezone.utc).timestamp()}
        seen = news.seen_titles(current_user.id, show) if current_user.is_authenticated else set()
        rows = [{**row, "order": order, "seen": row["external_id"] in seen} for order, row in enumerate(page["rows"])]
        page["rows"] = sorted(rows, key=lambda row: row["seen"])  # keeps the order within both groups
    else:
        posts = [post for post in my_news().posts if show == "all" or post.out == (show == "out")]
        page |= {"has_series": has_series, "posts": sorted(enumerate(posts), key=lambda row: not row[1].unread)}
    return fresh_page("releases.html", **page)


@app.post("/releases/seen")
def mark_seen():
    """Marks one row seen (unseen with seen=0). Without an id: all of For you, or the open list of All releases.

    Returns the new number for the badge.
    """
    tab, show, id = map(request.form.get, ("tab", "show", "id"))
    if tab == "you":
        ids = news.post_ids([post for post in my_news().posts if id in (None, str(post.id))])
    elif tab == "all" and show in RELEASE_LISTS:
        rows, _, _ = RELEASE_LISTS[show][1]()
        ids = news.listed_ids(show, [row for row in rows if id in (None, row["external_id"])])
    else:
        abort(400)
    if id and not ids:
        abort(404)
    news.set_seen(current_user.id, ids, request.form.get("seen") != "0")
    g.pop("news", None)  # count again
    return str(my_news().unread)


@app.post("/posts/<int:post_id>/open")
def open_post(post_id):
    """Marks a post read and opens its series."""
    post = next((post for post in my_news().posts if post.id == post_id), None)
    if post is None:
        abort(404)
    collection_id = post.series.id
    news.set_seen(current_user.id, news.post_ids([post]))
    return redirect(url_for("series", collection_id=collection_id))


# Entry types in the order pages show them.
TYPES = {
    "anime": "Anime", "tv": "TV series", "movie": "Films", "manga": "Manga", "novel": "Light novel", "book": "Books",
}


@app.template_filter()
def short_title(title, type, series_name):
    """The entry's title without the series name in front: "Season 4", or "The manga" if nothing is left."""
    rest = title.removeprefix(series_name)
    if not rest:
        return "The " + {"tv": "TV series", "movie": "film", "novel": "light novel"}.get(type, type)
    if rest == title or rest[0].isalnum():  # "Berserker" isn't part of "Berserk"
        return title
    rest = re.sub(r"^[\s:,]*([-–—]\s+)?", "", rest)
    # "2 will be removed" would read as a count, so a bare number keeps the full title.
    return rest if any(c.isalpha() for c in rest) else title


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


def type_address(type):
    """An entry type as it is in the address: /library?type=film."""
    return "film" if type == "movie" else type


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
    # From the charts on Profile: only entries with this score or of this type, and the series they are in.
    rating, type = request.args.get("rating"), request.args.get("type")
    if rating not in (None, *map(str, range(1, 11))) or type not in (None, *map(type_address, TYPES)):
        abort(404)
    matches = {}
    if rating or type:
        type = next((key for key in TYPES if type_address(key) == type), None)
        found = my_entries().filter(*[Entry.rating == int(rating)] if rating else [], *[Entry.type == type] if type else [])
        for entry in found.order_by(Entry.id):
            matches.setdefault(entry.collection_id, []).append(entry)
        rows = [row for row in rows if row.Collection.id in matches]
    genres = series_lists.library_genres(current_user.id)
    names = {genre.lower(): genre for found in genres.values() for genre in found}
    # One that isn't in the library (any more) stays on, so it can be turned off.
    asked = [text.strip().lower() for text in request.args.get("genre", "").split(",")]
    picked = sorted({names.get(text, text.title()) for text in asked if text})
    rows = [row for row in rows if genres.get(row.Collection.id, set()).issuperset(picked)]
    counts = {key: sum(key in ("all", row.Collection.category) for row in rows) for key in LIBRARY_TABS}
    rows = [row for row in rows if tab in ("all", row.Collection.category)]
    # How many series each chip leaves, so with other filters on too. What it changes the picked genres to is its address.
    genre_counts = Counter(genre for row in rows for genre in genres.get(row.Collection.id, ()))
    chips = [
        (genre, genre_counts[genre], genre in picked, ",".join(sorted({*picked} ^ {genre})).lower() or None)
        for genre in sorted({*genre_counts, *picked})
    ]
    held = {tuple(pair) for pair in my_entries().with_entities(Entry.collection_id, Entry.type).distinct()}
    kinds = {
        row.Collection.id: ", ".join(label for type, label in TYPES.items() if (row.Collection.id, type) in held)
        for row in rows
    }
    return fresh_page(
        "library.html", tabs=LIBRARY_TABS, tab=tab, counts=counts, sorts=LIBRARY_SORTS, sort=sort, sort_note=sort_note,
        rows=rows, kinds=kinds, matches=matches, chips=chips, genres=genres,
        filters={"rating": rating, "type": type and type_address(type), "genre": ",".join(picked).lower() or None},
        filter_name=" · ".join(filter(None, (rating and f"Rated {rating}", type and TYPES[type]))),
        q=request.args.get("q", ""),
        new_ids={item.series.id for item in [post for post in my_news().posts if post.unread] + my_news().waiting},
    )


@app.get("/collections/<int:collection_id>")
def series(collection_id):
    row = my_series().filter(Collection.id == collection_id).first_or_404()
    entries = my_entries().filter(Entry.collection_id == collection_id).order_by(Entry.id).all()
    groups = [(type, label, [e for e in entries if e.type == type]) for type, label in TYPES.items()]
    return fresh_page(
        "series.html", row=row, groups=[group for group in groups if group[2]], statuses_for=statuses_for,
        note_length=NOTE_LENGTH, ongoing=ONGOING, count_may_lag=count_may_lag,
        alert=next((item for item in my_news().posts + my_news().waiting if item.series.id == collection_id), None),
        other_series=Collection.query.filter(
            Collection.user_id == current_user.id, Collection.deleted_at.is_(None), Collection.id != collection_id
        ).order_by(SORT_NAME).all(),
    )


def statuses_for(type):
    now, verb = ("Watching", "watch") if type in ("anime", "tv", "movie") else ("Reading", "read")
    return [now, "Completed", f"Plan to {verb}", "Dropped"]


def default_status(type):
    return statuses_for(type)[2]


NOTE_LENGTH = 5000  # keeps a save under the 64 KB a browser may still send while a page closes
FIELDS = ("rating", "status", "progress", "note")


def apply_changes(entry, values):
    """Checks the values from a form and puts them on the entry. None means: leave that field alone."""
    rating, status, progress, note = map(values.get, FIELDS)
    if rating is not None:
        if rating not in ("", *map(str, range(1, 11))):
            abort(400)
        entry.rating = int(rating) if rating else None
    if status is not None:
        if status not in statuses_for(entry.type):
            abort(400)
        entry.status = status
    if progress is not None:
        if not entry.unit or not re.fullmatch(r"\d{1,5}", progress):
            abort(400)
        # Counting down must still work if progress is somehow past the latest release.
        if entry.total is not None and not count_may_lag(entry.type, entry.release_status) and int(progress) > max(entry.total, entry.progress or 0):
            abort(400)
        entry.progress = int(progress)
    if note is not None:
        if len(note) > NOTE_LENGTH:
            abort(400)
        entry.note = note.replace("\0", "") or None  # PostgreSQL can't store a zero character


@app.post("/entries/<int:entry_id>")
def update_entry(entry_id):
    """Saves any of: rating (1 to 10, or empty to clear it), status, progress, note.

    Returns the new series score as HTML.
    """
    entry = my_entries().filter(Entry.id == entry_id).first_or_404()
    values = {field: request.form.get(field) for field in FIELDS}
    if set(values.values()) == {None}:
        abort(400)
    apply_changes(entry, values)
    collection_id = entry.collection_id
    db.session.commit()
    return render_template("_series_score.html", row=my_series().filter(Collection.id == collection_id).one())


def active_collection(collection_id):
    return Collection.query.filter_by(
        id=collection_id, user_id=current_user.id, deleted_at=None
    ).first_or_404()


@app.post("/collections/<int:collection_id>/rename")
def rename_series(collection_id):
    collection = active_collection(collection_id)
    name = " ".join(request.form.get("name", "").split())
    if not 0 < len(name) <= 200:
        abort(400)
    collection.name = name
    db.session.commit()
    flash("Saved", "saved")
    return redirect(url_for("series", collection_id=collection_id))


@app.post("/collections/<int:collection_id>/poster")
def change_poster(collection_id):
    collection = active_collection(collection_id)
    entry = my_entries().filter(
        Entry.collection_id == collection_id, Entry.id == request.form.get("entry_id", type=int)
    ).first_or_404()
    cover_url = entry.cover_url
    try:
        title = next(iter(anilist.titles([entry.external_id])), None) if entry.source == "anilist" else None
    except anilist.AniListError:
        title = None
    collection.cover_url = cover_url
    collection.cover_color = title["cover_color"] if title else None  # the ring is violet without a colour
    db.session.commit()
    flash("Saved", "saved")
    return redirect(url_for("series", collection_id=collection_id))


@app.post("/entries/<int:entry_id>/move")
def move_entry(entry_id):
    """Moves an entry to the series in the form, or to a new one named after it."""
    entry = my_entries().filter(Entry.id == entry_id).first_or_404()
    if request.form.get("collection_id") == "new":
        target = Collection(
            user_id=current_user.id, name=entry.title, category=own_collection(entry.collection_id).category,
            cover_url=entry.cover_url,
        )
        db.session.add(target)
        db.session.flush()
    else:
        target = active_collection(request.form.get("collection_id", type=int))
    entry.collection_id = target.id
    target_id, name = target.id, target.name
    db.session.commit()
    flash(f"Moved to {name}", "saved")
    return redirect(url_for("series", collection_id=target_id))


# Both of these also find removed rows, so a double click on Remove is harmless and Undo works.
def own_collection(collection_id):
    return Collection.query.filter_by(id=collection_id, user_id=current_user.id).first_or_404()


def own_entry(entry_id):
    return Entry.query.join(Collection).filter(
        Entry.id == entry_id, Collection.user_id == current_user.id
    ).first_or_404()


def removed_ids(items):
    return {
        "collection_id": [item.id for item in items if isinstance(item, Collection)],
        "entry_id": [item.id for item in items if isinstance(item, Entry)],
    }


def mark_deleted(items):
    """Hides series and entries. The rows stay in the database.

    A series hides everything in it, so its entries keep their own deleted_at.
    """
    for item in items:
        if item.deleted_at is None:
            item.deleted_at = db.func.now()


def soft_delete(items, back_to="library"):
    """Hides series and entries, and shows "Removed. Undo" on the next page."""
    removed = removed_ids(items)
    mark_deleted(items)
    db.session.commit()
    flash({"series": removed["collection_id"], "entries": removed["entry_id"], "back_to": back_to}, "removed")


@app.post("/entries/<int:entry_id>/delete")
def delete_entry(entry_id):
    entry = own_entry(entry_id)
    collection_id = entry.collection_id
    soft_delete([entry], back_to="series")
    return redirect(url_for("series", collection_id=collection_id))


@app.post("/collections/<int:collection_id>/delete")
def delete_series(collection_id):
    soft_delete([own_collection(collection_id)])
    return redirect(url_for("library"))


@app.post("/collections/delete")
def delete_selected():
    """Removes every series ticked in the library. One bad id and nothing is removed."""
    ids = request.form.getlist("collection_id", type=int)
    if not ids:
        abort(400)
    items = [own_collection(id) for id in ids]
    if by_script():
        mark_deleted(items)
        db.session.commit()
        return "", 204
    soft_delete(items)
    return redirect(url_for("library"))


@app.post("/restore")
def restore():
    """Undo: brings back exactly the series and entries named in the form."""
    items = [own_collection(id) for id in request.form.getlist("collection_id", type=int)]
    entries = [own_entry(id) for id in request.form.getlist("entry_id", type=int)]
    if not items and not entries:
        abort(400)
    for item in items + entries:
        item.deleted_at = None
    collection_id = entries[0].collection_id if entries else None
    db.session.commit()
    if by_script():
        return "", 204
    if request.form.get("back_to") == "series" and collection_id:
        return redirect(url_for("series", collection_id=collection_id))
    return redirect(url_for("library"))


def my_entries():
    return Entry.query.join(Collection).filter(
        Collection.user_id == current_user.id, Collection.deleted_at.is_(None), Entry.deleted_at.is_(None)
    )


def my_anilist_ids():
    """{AniList id: id of the series it is in}, oldest first."""
    rows = my_entries().filter(Entry.source == "anilist").order_by(Entry.id)
    return {id: collection_id for id, collection_id in rows.with_entities(Entry.external_id, Entry.collection_id)}


def lock_user():
    # Makes a double click wait its turn, so it can't add the same title twice.
    User.query.filter_by(id=current_user.id).with_for_update().one()


def new_entry(collection_id, title):
    return Entry(
        collection_id=collection_id,
        source=title["source"],
        external_id=title["external_id"],
        type=title["type"],
        title=title["title"],
        cover_url=title["cover_url"],  # for manga and light novels AniList uses the volume 1 cover
        status=default_status(title["type"]),
        progress_unit=UNITS.get(title["type"]),
        latest_released=title["latest_released"],
        release_status=title["release_status"],
        genres=[EntryGenre(genre=genre) for genre in title["genres"]],
    )


@app.get("/add")
def add():
    q = request.args.get("q", "").strip()
    results, picked, error = [], [], None
    if q:
        try:
            results = anilist.search(q)
            # A suggestion was clicked: show only that title.
            picked = [title for title in results if title["external_id"] == request.args.get("id")]
        except anilist.AniListError:
            error = "AniList isn't answering right now. Try again in a minute."
    return render_template("add.html", q=q, results=picked or results, picked=picked, error=error), 502 if error else 200


@app.get("/suggest")
def suggest():
    """The list under a search box while you type. It only links to titles, so a wrong click adds nothing."""
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        abort(400)
    try:
        results = anilist.search(q)[:8]
    except anilist.AniListError:
        abort(502)
    response = make_response(render_template("_suggestions.html", q=q, results=results))
    response.cache_control.private = True
    response.cache_control.max_age = 300  # the browser reuses it when you type back and forth
    return response


@app.post("/collections")
def create_collection():
    external_id = request.form.get("external_id", type=int)
    if external_id is None or not 0 < external_id < 2**31:
        abort(400)
    back = request.form.get("back")  # only from Discover: its choices, so saving the checklist returns to them
    owned = my_anilist_ids()
    collection_id = owned.get(str(external_id))
    if collection_id is None:
        try:
            title, related, root = find_series(external_id, owned)
        except anilist.AniListError:
            error = "AniList isn't answering right now, so nothing was added. Try again in a minute."
            return render_template("add.html", q="", results=[], error=error), 502
        lock_user()
        owned |= my_anilist_ids()  # again, because a double click may just have added it
        collection_id = owned.get(title["external_id"])
        if collection_id is None:
            collection_id, _ = series_for(owned, related, root)
            db.session.add(new_entry(collection_id, title))
        db.session.commit()
    return redirect(url_for("pick_entries", collection_id=collection_id, back=back))


def by_script():
    """True for requests from add.js and library.js, which stay on their page and want data, not a new page."""
    return "stay" in request.values


def find_series(external_id, owned):
    """(the title, ids related to it, the root its series is named after or None if you own something related)."""
    try:
        title = next(iter(anilist.titles([external_id])), None)
        if title is None:
            abort(404)
        # First the quick check: is something you already have close to it? Only if not, find the root.
        related, root = anilist.nearest(external_id, owned.keys()), None
        if not related:
            root = anilist.franchise_root(external_id)
            related = anilist.related_ids(root["external_id"])
    finally:
        anilist.save_lookups()  # after an error too, so a second try has less to fetch
    return title, related, root


def series_for(owned, related, root):
    """(id of the series a new title goes in, True if it was just made)."""
    # A series that already holds part of this franchise gets the new entry; the best match wins.
    matches = Counter(owned[id] for id in owned if id in related)
    if matches:
        return matches.most_common(1)[0][0], False
    collection = Collection(
        user_id=current_user.id,
        name=root["title"],
        category="anime",
        cover_url=root["cover_url"],
        cover_color=root["cover_color"],
    )
    db.session.add(collection)
    db.session.flush()  # gives the collection its id
    return collection.id, True


def saved_series(collection_id, added, is_new, removed, in_library):
    """What add.js needs after a save: the series, and what Undo has to take out again."""
    collection = own_collection(collection_id)
    undo = {"collection_id": [collection.id]} if is_new else {"entry_id": [entry.id for entry in added]}
    return {
        "name": collection.name, "url": url_for("series", collection_id=collection.id),
        "undo": undo if added else None, "removed": removed, "in_library": in_library,
    }


@app.route("/add/<int:external_id>", methods=["GET", "POST"])
def add_series(external_id):
    """The checklist in the Add box, for a title you don't have yet. Nothing is added until it is saved."""
    if not 0 < external_id < 2**31:
        abort(404)
    owned = my_anilist_ids()
    if request.method == "GET" and str(external_id) in owned:
        return pick_entries(owned[str(external_id)])
    try:
        titles = anilist.checklist([str(external_id)])
        if not titles:
            abort(404)
        if request.method == "GET":
            mangadex.add_chapters_out(titles)
            return show_checklist("_checklist.html", titles, first=str(external_id), url=request.path)
        picked = request.form.getlist("external_id")
        _, related, root = find_series(external_id, owned) if picked else (None, None, None)
    except anilist.AniListError:
        abort(502)
    lock_user()
    owned |= my_anilist_ids()
    collection_id, is_new = None, False
    # Only make a series if something goes in it. A second click finds the titles already there.
    if any(title["external_id"] in picked and title["external_id"] not in owned for title in titles):
        collection_id, is_new = series_for(owned, related, root)
    return save_checklist(titles, collection_id or owned.get(str(external_id)), is_new)


@app.route("/collections/<int:collection_id>/add", methods=["GET", "POST"])
def pick_entries(collection_id):
    collection = active_collection(collection_id)
    entries = Entry.query.filter_by(collection_id=collection.id, source="anilist").order_by(Entry.id).all()
    # With nothing left, use the removed entries, so you can still add to an empty series.
    ids = [e.external_id for e in entries if e.deleted_at is None] or [e.external_id for e in entries]
    titles, error = [], None
    try:
        titles = anilist.checklist(ids)
    except anilist.AniListError:
        if by_script():
            abort(502)
        error = "AniList isn't answering right now. Reload this page in a minute."
    if request.method == "POST" and not error:
        lock_user()
        return save_checklist(titles, collection.id)
    mangadex.add_chapters_out(titles)
    template = "_checklist.html" if by_script() else "pick_entries.html"
    return show_checklist(template, titles, collection, error), 502 if error else 200


def show_checklist(template, titles, collection=None, error=None, first=None, url=None):
    """first is the title that starts ticked, url is where Save sends the form. Both only matter in the Add box."""
    return fresh_page(
        template, collection=collection, titles=titles, error=error, first=first,
        url=url or url_for("pick_entries", collection_id=collection.id, back=request.args.get("back")),
        owned={e.external_id: e for e in my_entries().filter(Entry.source == "anilist")},
        statuses_for=statuses_for, default_status=default_status, units=UNITS, ongoing=ONGOING,
        count_may_lag=count_may_lag,
        entry_count=my_entries().filter(Entry.collection_id == collection.id).count() if collection else 0,
    )


def save_checklist(titles, collection_id, is_new=False):
    """Saves what was ticked, unticked and changed. New titles go in this series."""
    owned = {e.external_id: e for e in my_entries().filter(Entry.source == "anilist")}
    picked = set(request.form.getlist("external_id"))
    removing = [own_entry(id) for id in request.form.getlist("remove", type=int)]
    added = []
    for title in titles:
        id = title["external_id"]
        entry = owned.get(id)
        if entry in removing:
            continue
        if entry is None:
            if id not in picked:
                continue
            entry = new_entry(collection_id, title)
            db.session.add(entry)
            added.append(entry)
        else:
            entry.release_status = title["release_status"]
            if title["latest_released"] is not None:
                entry.latest_released = title["latest_released"]
        with db.session.no_autoflush:  # nothing is written until every item has been checked
            apply_changes(entry, {field: request.form.get(f"{field}_{id}") for field in FIELDS})
    if removing and request.form.get("remove_series") and not my_entries().filter(
        Entry.collection_id == collection_id, Entry.id.notin_([entry.id for entry in removing])
    ).count():
        removing = [own_collection(collection_id)] + [e for e in removing if e.collection_id != collection_id]
    if by_script():
        mark_deleted(removing)
        db.session.commit()
        mine = my_anilist_ids()
        left = [mine[title["external_id"]] for title in titles if title["external_id"] in mine]
        if not left and not removing:
            abort(400)  # nothing was ticked
        return saved_series(
            collection_id or (left or [removing[0].collection_id])[0], added, is_new,
            removed=removed_ids(removing) if removing else None, in_library=bool(left),
        )
    if removing:
        soft_delete(removing)  # saves everything above too
    else:
        db.session.commit()
        flash("Saved", "saved")
    if "back" in request.args:
        return redirect(url_for("discover") + "?" + request.args["back"])
    return redirect(url_for("library"))


@app.post("/undo-add")
def undo_add():
    """Undo right after adding: takes out exactly the series or entries named in the form."""
    items = [own_collection(id) for id in request.form.getlist("collection_id", type=int)]
    items += [own_entry(id) for id in request.form.getlist("entry_id", type=int)]
    if not items:
        abort(400)
    mark_deleted(items)
    db.session.commit()
    return "", 204


@app.get("/profile")
def profile():
    return fresh_page(
        "profile.html", genre=favourite_genre(), labels=TYPES, type_address=type_address, bio_length=BIO_LENGTH,
        hidden_series=series_lists.hidden_series(current_user.id), **stats_for(current_user.id),
    )


BIO_LENGTH = 160


@app.post("/profile/bio")
def save_bio():
    bio = " ".join(request.form.get("bio", "").replace("\0", "").split())
    if len(bio) > BIO_LENGTH:
        abort(400)
    current_user.bio = bio or None
    db.session.commit()
    flash("Saved", "saved")
    return redirect(url_for("profile"))


IMAGE_BYTES = 1024 * 1024  # profile.js shrinks pictures to far below this


@app.get("/profile/<any(avatar, banner):kind>")
def profile_image(kind):
    """Your own picture. Its address changes with every upload, so the browser may keep it."""
    data = getattr(current_user, kind)
    if data is None:
        abort(404)
    response = make_response(data)
    response.headers.update({
        "Content-Type": "image/jpeg", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=31536000",
    })
    return response


@app.post("/profile/<any(avatar, banner):kind>")
def save_profile_image(kind):
    """Saves the picture sent by profile.js, or removes it if the form says remove."""
    request.max_content_length = IMAGE_BYTES + 10_000  # the form around the file takes a little too
    image = request.files.get("image")
    if image:
        data = image.read()
        if not data.startswith(b"\xff\xd8\xff"):  # every JPEG starts like this, and profile.js always sends one
            abort(400)
    elif "remove" in request.form:
        data = None
    else:
        abort(400)
    setattr(current_user, kind, data)
    setattr(current_user, f"{kind}_at", datetime.now(timezone.utc) if data else None)
    db.session.commit()
    flash("Saved", "saved")
    return ("", 204) if data else redirect(url_for("profile"))
