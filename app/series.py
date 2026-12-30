"""Series for Discover and Recommend: every season and film of a story as one row, with one score.

Built in the background by refresh() and saved, so the pages only read the database.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from flask import g

from app import anilist
from app.models import Collection, Entry, EntryGenre, HiddenGenre, HiddenSeries, Series, SeriesPart, db, insert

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
    rows = [row for root, parts in franchises if (row := _series(root, parts, now))]
    saved = {row["root_id"] for row in rows}
    # All in one go, so a page never sees half a list.
    db.session.execute(db.delete(SeriesPart))
    db.session.execute(db.delete(Series))
    if rows:
        db.session.execute(db.insert(Series), rows)
        db.session.execute(db.insert(SeriesPart), [
            {"external_id": str(id), "root_id": root["id"]}
            for root, parts in franchises if root["id"] in saved for id in {root["id"], *(part["id"] for part in parts)}
        ])
    db.session.commit()
    return len(rows)


def refresh_if_old():
    """Returns True if it refreshed."""
    last = updated_at()
    if last and last > datetime.now(timezone.utc) - MAX_AGE:
        return False
    refresh()
    return True


def _series(root, parts, now):
    """The row to save, or None if no part counts towards the score."""
    anime = [part for part in parts if part["type"] == "ANIME" and part["format"] in SCORED_FORMATS]
    # Small web extras would pull a series down as much as a whole season, so short formats must be well known to count.
    scores = [
        part["averageScore"] for part in anime if part.get("averageScore")
        and (part["format"] in ("TV", "MOVIE") or (part.get("popularity") or 0) > POPULARITY)
    ]
    if not scores:
        return None
    genres = Counter(genre for part in anime for genre in part["genres"])
    title = anilist.title(root)
    dates = [
        "{:04}-{:02}-{:02}".format(date["year"], date.get("month") or 0, date.get("day") or 0)
        for part in anime if (date := part["startDate"])["year"] and part.get("status") != "NOT_YET_RELEASED"
    ]
    return {
        "root_id": root["id"], "title": title["title"], "cover_url": title["cover_url"],
        # The root is often a manga, but someone adding from a list of anime wants the first season.
        "first_id": str(min(anime, key=anilist.start)["id"]),
        "score": sum(scores) / len(scores) / 10, "parts": len(scores),
        "popularity": max(part.get("popularity") or 0 for part in anime),
        "genres": ", ".join(genre for genre, _ in genres.most_common()),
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


# Recommend

LIKED, DISLIKED = 8, 5  # a series rated 8 or more is liked, below 5 disliked
RATED_NEEDED = 3  # with fewer rated series, only the series score counts


def recommendations(user_id, genre=None):
    """The 20 best series for this user that they have no part of. Each row also gets a reason."""
    rows = _visible(genre, user_id).filter(Series.root_id.notin_(owned_roots(user_id))).order_by(*SORTS["score"][1]).all()
    rated = _rated(user_id)
    if len(rated) < RATED_NEEDED:
        rated = []
    weights = _genre_weights(rated)
    liked = [series for series in rated if series[1] >= LIKED]

    def adjusted(row):  # at most one point up or down
        genres = row.genres.split(", ")
        return row.score + sum(weights.get(genre, 0) for genre in genres) / len(genres)

    rows = sorted(rows, key=adjusted, reverse=True)[:20]
    for row in rows:
        row.reason = _reason(set(row.genres.split(", ")), liked)
    return rows


def _rated(user_id):
    """[(name, average rating, genres)] of every series this user has rated."""
    mine = (Collection.user_id == user_id, Collection.deleted_at.is_(None), Entry.deleted_at.is_(None))
    genres = {}
    for id, genre in db.session.query(Entry.collection_id, EntryGenre.genre).join(
        EntryGenre, EntryGenre.entry_id == Entry.id
    ).join(Collection).filter(*mine).distinct():
        genres.setdefault(id, set()).add(genre)
    rated = db.session.query(Collection.id, Collection.name, db.func.avg(Entry.rating)).join(
        Entry, Entry.collection_id == Collection.id
    ).filter(*mine, Entry.rating.isnot(None)).group_by(Collection.id, Collection.name).order_by(Collection.id)
    return [(name, float(average), genres.get(id, set())) for id, name, average in rated]


def _genre_weights(rated):
    """{genre: from -1 (disliked) to 1 (liked)}. The + 2 keeps one single series from deciding a genre."""
    up = Counter(genre for _, rating, genres in rated if rating >= LIKED for genre in genres)
    down = Counter(genre for _, rating, genres in rated if rating < DISLIKED for genre in genres)
    return {genre: (up[genre] - down[genre]) / (up[genre] + down[genre] + 2) for genre in up | down}


def _reason(genres, liked):
    """Names the liked series that is most like this one."""
    alike = [
        (len(genres & theirs) / len(genres | theirs), rating, name) for name, rating, theirs in liked if genres & theirs
    ]
    if not alike:
        return "High score on AniList"
    _, rating, name = max(alike)
    return f"Because you rated {name} {rating:.1f}".removesuffix(".0")
