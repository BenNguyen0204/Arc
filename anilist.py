"""AniList search. Everything here returns titles in one shared format:
source, external_id, title, type, year, cover_url, cover_color."""
import json
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.request import Request, urlopen

from sqlalchemy.exc import IntegrityError

from models import ApiCache, db

MAX_AGE = timedelta(days=1)
FIELDS = "id type format isAdult startDate { year } title { romaji english } coverImage { large color }"
SEARCH = """query ($search: String) { Page(perPage: 30) {
  media(search: $search, isAdult: false, sort: SEARCH_MATCH) { %s } } }""" % FIELDS
RELATED = """query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, isAdult: false) { %s
  relations { edges { relationType(version: 2) node { id } } } } } }""" % FIELDS
# Same story only: spin-offs, side stories and recaps are left out.
SAME_SERIES = {"PREQUEL", "SEQUEL", "SOURCE", "ADAPTATION"}


class AniListError(Exception):
    pass


def search(text):
    text = " ".join(text.lower().split())[:100]
    return _cached(f"search:{text}", lambda: [_title(m) for m in _fetch(SEARCH, search=text)])


def series(external_id):
    """The title itself plus its seasons, manga and light novels, oldest first."""
    return _cached(f"series:{external_id}", lambda: _find_series(int(external_id)))


def _find_series(first_id):
    # A title only links to its direct neighbours, so follow the links step by step.
    seen, step, titles = {first_id}, [first_id], []
    # shortcut: at most 8 steps of 50 titles, raise if a very long series comes back incomplete
    for _ in range(8):
        if not step:
            break
        linked = []
        for media in _fetch(RELATED, ids=step[:50]):
            titles.append(_title(media))
            for edge in media["relations"]["edges"]:
                if edge["relationType"] in SAME_SERIES and edge["node"]["id"] not in seen:
                    seen.add(edge["node"]["id"])
                    linked.append(edge["node"]["id"])
        step = linked
    return sorted(titles, key=lambda t: t["year"] or 9999)


def _title(media):
    if media["format"] == "MOVIE":
        kind = "movie"
    elif media["format"] == "NOVEL":
        kind = "novel"
    else:
        kind = media["type"].lower()  # anime / manga
    return {
        "source": "anilist",
        "external_id": str(media["id"]),
        "title": (media["title"]["english"] or media["title"]["romaji"]).strip(),
        "type": kind,
        "year": media["startDate"]["year"],
        "cover_url": media["coverImage"]["large"],
        "cover_color": media["coverImage"]["color"],
    }


def _fetch(query, **variables):
    request = Request(
        "https://graphql.anilist.co",
        json.dumps({"query": query, "variables": variables}).encode(),
        {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "anime-tracker/1.0"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)["data"]["Page"]["media"]
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        raise AniListError from error


def _cached(key, load):
    # shortcut: old rows are refreshed but never deleted, add a cleanup if the table gets big
    row = db.session.get(ApiCache, key)
    now = datetime.now(timezone.utc)
    if row and row.fetched_at.replace(tzinfo=timezone.utc) > now - MAX_AGE:
        return row.data
    try:
        data = load()
    except AniListError:
        if row:
            return row.data  # old data beats an error page
        raise
    db.session.merge(ApiCache(key=key, data=data, fetched_at=now))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()  # another request saved the same key first
    return data
