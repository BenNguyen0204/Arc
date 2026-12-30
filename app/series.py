"""Series for Discover: every season and film of a story as one row, with one score.

Built in the background by refresh() and saved, so the pages only read the database.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from flask import g

from app import anilist
from app.models import Collection, Entry, HiddenGenre, HiddenSeries, Series, SeriesPart, db, insert

MAX_AGE = timedelta(days=1)
SCORED_FORMATS = ("TV", "TV_SHORT", "ONA", "MOVIE")
POPULARITY = 50000  # how many AniList users have the best known part in their list
# One line per sort on Discover: address, label, the order.
SORTS = {
    "score": ("Score", (Series.score.desc(), Series.popularity.desc())),
    "popularity": ("Popularity", (Series.popularity.desc(),)),
    "newest": ("Newest", (Series.started.desc().nulls_last(), Series.popularity.desc())),
}


def refresh():
    """Groups all popular anime into series and saves them. Takes minutes. Returns how many series there are."""
    g.anilist_patient = True
    try:
        popular = anilist.popular_ids(POPULARITY)
        # Library titles too, so each one is matched to its series however far from it AniList links it.
        library = {int(id) for id, in db.session.query(Entry.external_id).filter_by(source="anilist").distinct()}
        franchises = anilist.franchises(popular, library)
    finally:
        anilist.save_lookups()  # after an error too, so the next try has less to fetch
        g.anilist_patient = False
    now = datetime.now(timezone.utc)
    # With the title anilist.py grouped them by, often a manga, so someone who only has that one owns the series too.
    groups = [(row, {root["id"], *(part["id"] for part in parts)}) for root, parts in franchises if (row := _series(parts, now))]
    # All in one go, so a page never sees half a list.
    db.session.execute(db.delete(SeriesPart))
    db.session.execute(db.delete(Series))
    if groups:
        db.session.execute(db.insert(Series), [row for row, _ in groups])
        db.session.execute(db.insert(SeriesPart), [
            {"external_id": str(id), "root_id": row["root_id"]} for row, ids in groups for id in ids
        ])
    db.session.commit()
    return len(groups)


def refresh_if_old():
    """Returns True if it refreshed."""
    last = updated_at()
    if last and last > datetime.now(timezone.utc) - MAX_AGE:
        return False
    refresh()
    return True


def _series(parts, now):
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
    # One odd film out of 36 doesn't make Detective Conan a music series: a genre needs a tenth of the parts, or the root.
    genres = Counter(genre for part in main for genre in part["genres"])
    genres = [genre for genre, count in genres.most_common() if count >= len(main) / 10 or genre in root["genres"]]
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
        "started": max(dates, default=None), "updated_at": now,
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


def hidden_genres(user_id):
    return {genre for genre, in db.session.query(HiddenGenre.genre).filter_by(user_id=user_id)}


def set_genre_hidden(user_id, genre, hide):
    if hide:
        db.session.execute(insert(HiddenGenre).values(user_id=user_id, genre=genre).on_conflict_do_nothing())
    else:
        HiddenGenre.query.filter_by(user_id=user_id, genre=genre).delete()
    db.session.commit()


def genres():
    """Every genre a series has, A to Z."""
    return sorted({genre for text, in db.session.query(Series.genres) for genre in text.split(", ") if genre})


def _has(genre):
    # The commas keep a genre from matching part of another one's name.
    return (", " + Series.genres + ", ").contains(f", {genre}, ", autoescape=True)


def _visible(genre, user_id):
    """A query for the series in a genre (None is all), without what this user has hidden. Visitors hide nothing."""
    query = Series.query.filter(Series.popularity > POPULARITY)
    if genre:
        query = query.filter(_has(genre))
    if user_id:
        query = query.filter(
            Series.root_id.notin_(hidden_roots(user_id)), *(~_has(hidden) for hidden in hidden_genres(user_id))
        )
    return query


def top_anime(genre=None, user_id=None, hide_owned=False, sort="score"):
    """The first 50 series. Returns (rows, updated_at, ok), like the lists in anilist.py."""
    query = _visible(genre, user_id)
    if hide_owned:
        query = query.filter(Series.root_id.notin_(owned_roots(user_id)))
    return query.order_by(*SORTS[sort][1]).limit(50).all(), updated_at(), True
