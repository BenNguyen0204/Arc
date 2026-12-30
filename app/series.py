"""Series for Discover: every season and film of a story as one row, with one score.

Built in the background by refresh() and saved, so the pages only read the database.
"""
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from flask import current_app, g

from app import anilist
from app.models import Collection, Entry, EntryGenre, GenreList, HiddenSeries, Series, SeriesPart, db, insert

MAX_AGE = timedelta(days=1)
SCORED_FORMATS = ("TV", "TV_SHORT", "ONA", "MOVIE")
POPULARITY = 50000  # how many AniList users have the best known part in their list
# Genres with fewer than SPARE such series, like Mecha, also get less known ones: the best PAGES x 50 titles above this.
GENRE_POPULARITY = 5000
SIZE = 50  # how many series a list shows, also in fill-list.js
SPARE = 100  # more than SIZE, so there are others to show when you hide some
PAGES = 3
# One line per sort on Discover: address, label, the order.
SORTS = {
    "score": ("Score", (Series.score.desc(), Series.popularity.desc())),
    "popularity": ("Popularity", (Series.popularity.desc(),)),
    "newest": ("Newest", (Series.started.desc().nulls_last(), Series.popularity.desc())),
}


def refresh():
    """Groups all popular anime into series and saves them. Takes minutes. Returns how many series there are."""
    g.anilist_pace = 3  # 20 a minute, which leaves some of AniList's 30 for visitors
    try:
        groups = _groups(anilist.popular_ids(POPULARITY))
        anilist.save_lookups()  # the server may fall asleep halfway
        counts = Counter(genre for row, _ in groups for genre in row["genres"].split(", "))
        ids, lists = set(), []
        for genre in anilist.anime_genres():
            if counts[genre] < SPARE:
                page = 1
                while page and page <= PAGES:
                    found, page = anilist.genre_ids(genre, GENRE_POPULARITY, page)
                    ids.update(found)
                lists.append({"genre": genre, "next_page": page, "updated_at": datetime.now(timezone.utc)})
        have = {id for _, parts in groups for id in parts}
        groups += [group for group in _groups(ids - have) if not group[1] & have]
    finally:
        anilist.save_lookups()  # after an error too, so the next try has less to fetch
        g.anilist_pace = None
    now = datetime.now(timezone.utc)
    # All in one go, so a page never sees half a list.
    with _saving:
        for table in (SeriesPart, Series, GenreList):
            db.session.execute(db.delete(table))
        if lists:
            db.session.execute(db.insert(GenreList), lists)
        _save(groups, now)
    return len(groups)


def _groups(ids):
    """These titles as [(series row, the ids of all its parts)]."""
    # Library titles too, so each one is matched to its series however far from it AniList links it.
    library = {int(id) for id, in db.session.query(Entry.external_id).filter_by(source="anilist").distinct()}
    # With the title anilist.py grouped them by, often a manga, so someone who only has that one owns the series too.
    return [
        (row, {root["id"], *(part["id"] for part in parts)})
        for root, parts in anilist.franchises(ids, library) if (row := _series(parts))
    ]


def _save(groups, updated_at):
    if groups:
        db.session.execute(db.insert(Series), [{**row, "updated_at": updated_at} for row, _ in groups])
        db.session.execute(db.insert(SeriesPart), [
            {"external_id": str(id), "root_id": row["root_id"]} for row, ids in groups for id in ids
        ])
    db.session.commit()


# Filling up a short genre while someone looks at it

# shortcut: known per process, like the hourly jobs in news.py. Move to the database if there are ever several processes.
_starting = threading.Lock()
_saving = threading.Lock()  # so a refresh and load_more don't add the same series
_loading = set()  # genres
_failed = {}  # {genre: when to try again, on time.monotonic's clock}


def is_loading(genre):
    return genre in _loading


def load_more(genre, shown):
    """Starts looking for more series if this genre shows fewer than 50. Returns "loading", "failed" or None."""
    if not genre or shown >= SIZE:
        return None
    saved = db.session.get(GenreList, genre)
    if saved and saved.next_page is None:
        return None  # AniList has no more
    with _starting:
        if genre in _loading:
            return "loading"
        if time.monotonic() < _failed.get(genre, 0):
            return "failed"
        _loading.add(genre)
    run_in_background(_load_page, current_app._get_current_object(), genre)
    return "loading"


def run_in_background(job, *args):
    threading.Thread(target=job, args=args, daemon=True).start()


def _load_page(app, genre):
    """Adds the series of the next page of AniList's list for this genre."""
    try:
        with app.app_context():
            g.anilist_pace = 1  # someone is waiting
            try:
                saved = db.session.get(GenreList, genre)
                ids, next_page = anilist.genre_ids(genre, GENRE_POPULARITY, saved.next_page if saved else 1)
                groups = _groups(set(ids) - _saved_parts(ids))
                with _saving:
                    have = _saved_parts([id for _, parts in groups for id in parts])
                    now = datetime.now(timezone.utc)
                    db.session.merge(GenreList(genre=genre, next_page=next_page, updated_at=now))
                    # With the time of the last refresh, or an old one if there was none, so the next one isn't put off.
                    _save([group for group in groups if not group[1] & have], updated_at() or now - MAX_AGE)
            finally:
                db.session.rollback()
                anilist.save_lookups()
    except Exception as error:  # nobody else would see it, and the page has to stop waiting
        app.logger.warning("Couldn't load more %s series: %r", genre, error)
        _failed[genre] = time.monotonic() + 60
    finally:
        _loading.discard(genre)


def _saved_parts(ids):
    rows = db.session.query(SeriesPart.external_id).filter(SeriesPart.external_id.in_([str(id) for id in ids]))
    return {int(id) for id, in rows}


def refresh_if_old():
    """Returns True if it refreshed."""
    last = updated_at()
    if last and last > datetime.now(timezone.utc) - MAX_AGE:
        return False
    refresh()
    return True


def _common(parts, root):
    """The genres of a series, most common first, from the genres of each part and of its root."""
    # One odd film out of 36 doesn't make Detective Conan a music series: a genre needs a tenth of the parts, or the root.
    counts = Counter(genre for genres in parts for genre in genres)
    return [genre for genre, count in counts.most_common() if count >= len(parts) / 10 or genre in root]


def _series(parts):
    """The row to save, or None if no part counts towards the score."""
    anime = [part for part in parts if part["type"] == "ANIME" and part["format"] in SCORED_FORMATS]
    # Small web extras and trailers would weigh as much as a whole season, so short formats must be well known to count.
    main = [part for part in anime if part["format"] in ("TV", "MOVIE") or (part.get("popularity") or 0) > POPULARITY]
    scores = [part["averageScore"] for part in main if part.get("averageScore")]
    if not scores:
        return None
    # Named after its first show, or its first film if it has no show. Akira is the film, not the show still to come.
    out = [part for part in main if part.get("status") != "NOT_YET_RELEASED"] or main
    root = min([part for part in out if part["format"] != "MOVIE"] or out, key=anilist.start)
    title = anilist.title(root)
    genres = _common([part["genres"] for part in main], root["genres"])
    dates = [
        "{:04}-{:02}-{:02}".format(date["year"], date.get("month") or 0, date.get("day") or 0)
        for part in anime if (date := part["startDate"])["year"] and part.get("status") != "NOT_YET_RELEASED"
    ]
    return {
        "root_id": root["id"], "title": title["title"], "cover_url": title["cover_url"],
        "first_id": str(root["id"]),
        "score": sum(scores) / len(scores) / 10, "parts": len(scores),
        "popularity": max(part.get("popularity") or 0 for part in anime),
        "genres": ", ".join(genres),
        "started": max(dates, default=None),
    }


def updated_at():
    """When the series were last refreshed, or None if they never were."""
    last = db.session.query(db.func.max(Series.updated_at)).scalar()
    return last and last.replace(tzinfo=last.tzinfo or timezone.utc)


def owned_roots(user_id):
    """A query for the root ids of every series this user has any part of."""
    return db.session.query(SeriesPart.root_id).join(Entry, Entry.external_id == SeriesPart.external_id).join(
        Collection
    ).filter(
        Entry.source == "anilist", Collection.user_id == user_id,
        Collection.deleted_at.is_(None), Entry.deleted_at.is_(None),
    )


def owned_series(user_id):
    """{root id: id of the series in this user's library}. The oldest one, if they split it."""
    return dict(owned_roots(user_id).add_columns(Collection.id).order_by(Collection.id.desc()).all())


def hidden_roots(user_id):
    """A query for the root ids of the series this user is not interested in."""
    # Through the parts, so it still works if a later refresh finds a different root for the series.
    return db.session.query(SeriesPart.root_id).join(
        HiddenSeries, SeriesPart.external_id == db.cast(HiddenSeries.root_anilist_id, db.Text)
    ).filter(HiddenSeries.user_id == user_id)


def hidden_series(user_id):
    return Series.query.filter(Series.root_id.in_(hidden_roots(user_id))).order_by(Series.title).all()


def set_hidden(user_id, root_id, hide):
    if hide:
        db.session.execute(insert(HiddenSeries).values(user_id=user_id, root_anilist_id=root_id).on_conflict_do_nothing())
    else:
        parts = db.session.query(db.cast(SeriesPart.external_id, db.Integer)).filter_by(root_id=root_id)
        db.session.execute(db.delete(HiddenSeries).where(
            HiddenSeries.user_id == user_id, HiddenSeries.root_anilist_id.in_(parts)
        ), execution_options={"synchronize_session": False})
    db.session.commit()


def library_genres(user_id):
    """{series in this user's library: its genres}. As on Discover, or by the same rule if the series isn't there."""
    entries = db.session.query(Entry).join(Collection).filter(
        Collection.user_id == user_id, Collection.deleted_at.is_(None), Entry.deleted_at.is_(None)
    )
    found = {}
    on_discover = entries.filter(Entry.source == "anilist").join(SeriesPart, SeriesPart.external_id == Entry.external_id).join(Series)
    for id, text in on_discover.with_entities(Entry.collection_id, Series.genres).distinct():
        found.setdefault(id, set()).update(genre for genre in text.split(", ") if genre)
    others = {}
    genres = entries.outerjoin(EntryGenre).filter(Entry.collection_id.notin_(found)).order_by(Entry.id)
    for id, entry_id, genre in genres.with_entities(Entry.collection_id, Entry.id, EntryGenre.genre):
        parts = others.setdefault(id, {})
        parts.setdefault(entry_id, []).extend([genre] if genre else [])
    for id, parts in others.items():
        parts = list(parts.values())
        found[id] = set(_common(parts, parts[0]))  # the first one added stands in for the main title
    return found


def _has(genre):
    # The commas keep a genre from matching part of another one's name.
    return (", " + Series.genres + ", ").contains(f", {genre}, ", autoescape=True)


def _visible(genre, user_id):
    """A query for the series in a genre (None is all), without what this user has hidden. Visitors hide nothing."""
    filled_up = genre and db.session.get(GenreList, genre)
    query = Series.query.filter(Series.popularity > (GENRE_POPULARITY if filled_up else POPULARITY))
    if genre:
        query = query.filter(_has(genre))
    if user_id:
        query = query.filter(Series.root_id.notin_(hidden_roots(user_id)))
    return query


def top_anime(genre=None, user_id=None, hide_owned=False, sort="score"):
    """The first 50 series. Returns (rows, updated_at, ok), like the lists in anilist.py."""
    query = _visible(genre, user_id)
    if hide_owned:
        query = query.filter(Series.root_id.notin_(owned_roots(user_id)))
    return query.order_by(*SORTS[sort][1]).limit(SIZE).all(), updated_at(), True
