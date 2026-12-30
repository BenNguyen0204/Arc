"""Series for the Discover page: every season and film of a story as one row, with one score.

Built in the background by refresh() and saved, so the pages only read the database.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from flask import g

from app import anilist
from app.models import Collection, Entry, Series, SeriesPart, db

MAX_AGE = timedelta(days=1)
SCORED_FORMATS = ("TV", "TV_SHORT", "ONA", "MOVIE")
POPULARITY = 50000  # how many AniList users have the best known part in their list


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
            {"external_id": str(part["id"]), "root_id": root["id"]}
            for root, parts in franchises if root["id"] in saved for part in parts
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
    return {
        "root_id": root["id"], "title": title["title"], "cover_url": title["cover_url"],
        # The root is often a manga, but someone adding from a list of anime wants the first season.
        "first_id": str(min(anime, key=anilist.start)["id"]),
        "score": sum(scores) / len(scores) / 10, "parts": len(scores),
        "popularity": max(part.get("popularity") or 0 for part in anime),
        "genres": ", ".join(genre for genre, _ in genres.most_common()), "updated_at": now,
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


def top_anime(genre=None, hide_for=None):
    """The 50 best series, without the ones this user id has any part of. Returns (rows, updated_at, ok), like the lists in anilist.py."""
    query = Series.query.filter(Series.popularity > POPULARITY)
    if genre:  # any part has it. The commas keep a genre from matching part of another one's name.
        query = query.filter((", " + Series.genres + ", ").contains(f", {genre}, ", autoescape=True))
    if hide_for:
        query = query.filter(Series.root_id.notin_(owned_roots(hide_for)))
    return query.order_by(Series.score.desc(), Series.popularity.desc()).limit(50).all(), updated_at(), True
