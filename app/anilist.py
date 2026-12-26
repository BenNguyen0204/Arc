"""AniList search. Everything here returns titles in one shared format:
source, external_id, title, type, year, cover_url, cover_color, genres, latest_released,
released (False if it isn't out yet), start_date (text such as "Oct 2027", or None)."""
import json
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.request import Request, urlopen

from sqlalchemy.exc import IntegrityError

from app.models import ApiCache, db

MAX_AGE = timedelta(days=1)
FIELDS = "id type format status isAdult startDate { year month day } title { romaji english } coverImage { large color } genres episodes chapters volumes"
SEARCH = """query ($search: String) { Page(perPage: 30) {
  media(search: $search, isAdult: false, sort: SEARCH_MATCH) { %s } } }""" % FIELDS
RELATED = """query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, isAdult: false) { %s
  relations { edges { relationType(version: 2) node { id } } } } } }""" % FIELDS
PAGE_SIZE = 50  # the most AniList allows
TOP_ANIME = """query ($popularity: Int, $genres: [String], $page: Int) { Page(page: $page, perPage: 50) {
  media(type: ANIME, sort: SCORE_DESC, popularity_greater: $popularity, isAdult: false, genre_in: $genres) {
    %s averageScore } } }""" % FIELDS
RELEASED_BY_ID = "query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids) { id episodes chapters volumes } } }"
# The AniList field that holds the total for each type. AniList leaves it empty while a series is ongoing.
TOTALS = {"anime": "episodes", "manga": "chapters", "novel": "volumes"}
GENRES_BY_ID = "query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids) { id genres } } }"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FORMATS = {"TV_SHORT": "TV short", "MOVIE": "Movie", "SPECIAL": "Special"}
# Same story only: spin-offs, side stories, recaps, CHARACTER and OTHER links are left out.
SAME_SERIES = {"PREQUEL", "SEQUEL", "SOURCE", "ADAPTATION"}


class AniListError(Exception):
    pass


def search(text):
    text = " ".join(text.lower().split())[:100]
    return _cached(f"search:v2:{text}", lambda: [_title(m) for m in _fetch(SEARCH, search=text) if _is_entry(m)])


def series(external_id):
    """The title itself plus its seasons, manga and light novels, oldest first."""
    # v5: lists saved before titles had released and start_date must not be reused.
    return _cached(f"series:v5:{external_id}", lambda: _find_series(int(external_id)))


def top_anime(genre=None):
    """Rows for the Discover page, best first. Returns (rows, updated_at, ok) and never raises.

    ok is False when AniList failed: rows are then the last saved list, or empty if there is none.
    Each row is the shared title format plus format and score (out of 10).
    """
    return _cached_half_day(
        f"top:anime:{genre}" if genre else "top:anime", lambda: _load_top(popularity=50000, genre=genre)
    )


def recommendations(genre, owned, wanted=20):
    """The best anime in a genre whose ids are not in `owned`. Returns (rows, ok) and never raises.

    The saved pages are the same for everyone; owned titles are removed afterwards, on every request.
    """
    rows, seen, all_ok, page = [], set(owned), True, 1
    while True:
        titles, _, ok = _cached_half_day(
            f"recommend:anime:{genre}:{page}", lambda: _load_top(popularity=30000, genre=genre, page=page)
        )
        all_ok = all_ok and ok
        for title in titles:
            if title["external_id"] not in seen:
                seen.add(title["external_id"])
                rows.append(title)
        if len(rows) >= wanted or len(titles) < PAGE_SIZE:  # a short page is the last one
            return rows[:wanted], all_ok
        page += 1


def genres_by_id(external_ids):
    """Genres for titles already saved: {external_id: [genre, ...]}. For backfill_genres.py."""
    return {
        str(media["id"]): media["genres"]
        for media in _fetch(GENRES_BY_ID, ids=[int(i) for i in external_ids])
    }


def released_by_id(external_ids):
    """{external_id: {"anime": episodes, "manga": chapters, "novel": volumes}}. For update_released.py."""
    return {
        str(media["id"]): {type: media[field] for type, field in TOTALS.items()}
        for media in _fetch(RELEASED_BY_ID, ids=[int(i) for i in external_ids])
    }


def anime_genres():
    """Genre names for the filter. Empty if AniList failed and none are saved."""
    return _cached_half_day("genres:anime", _load_genres)[0]


def _load_top(popularity, genre=None, page=1):
    rows = [
        {
            **_title(media),
            "format": FORMATS.get(media["format"], media["format"]),
            "score": (media["averageScore"] or 0) / 10,
        }
        for media in _fetch(TOP_ANIME, popularity=popularity, genres=[genre] if genre else None, page=page)
    ]
    if not rows and not genre:  # a genre can really be empty, the full list can't
        raise AniListError("empty list")
    return rows


def _load_genres():
    # Adult titles are left out everywhere, so this genre would always be empty.
    genres = [g for g in _request("query { GenreCollection }")["GenreCollection"] if g != "Hentai"]
    if not genres:
        raise AniListError("no genres")
    return genres


_top_retry_at = 0


def _cached_half_day(key, load):
    def load_unless_waiting():
        # After a failure wait a minute, so visitors don't each sit through a slow timeout.
        global _top_retry_at
        if time.monotonic() < _top_retry_at:
            raise AniListError
        try:
            return load()
        except (AniListError, KeyError, TypeError, AttributeError) as error:
            _top_retry_at = time.monotonic() + 60
            raise AniListError from error

    try:
        return _cached_with_age(key, load_unless_waiting, timedelta(hours=12))
    except AniListError:
        return [], None, False


def _find_series(first_id):
    # A title only links to its direct neighbours, so follow the links step by step.
    seen, step, titles = {first_id}, [first_id], []
    # shortcut: at most 8 steps of 50 titles, raise if a very long series comes back incomplete
    for _ in range(8):
        if not step:
            break
        linked = []
        for media in _fetch(RELATED, ids=step[:50]):
            if _is_entry(media):
                titles.append(_title(media))
            for edge in media["relations"]["edges"]:
                if edge["relationType"] in SAME_SERIES and edge["node"]["id"] not in seen:
                    seen.add(edge["node"]["id"])
                    linked.append(edge["node"]["id"])
        step = linked
    return sorted(titles, key=lambda t: t["year"] or 9999)


def _is_entry(media):
    return media["format"] != "MUSIC"  # trailers and music videos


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
        "genres": media["genres"],
        "latest_released": media.get(TOTALS.get(kind)),
        "released": media.get("status") != "NOT_YET_RELEASED",
        "start_date": _date_text(media["startDate"]),
    }


def _date_text(date):
    """AniList often knows only the year, or the year and month."""
    month = date.get("month") and MONTHS[date["month"] - 1]
    parts = [month and date.get("day"), month, date["year"]]
    return " ".join(str(part) for part in parts if part) if date["year"] else None


def _fetch(query, **variables):
    try:
        return _request(query, **variables)["Page"]["media"]
    except (KeyError, TypeError) as error:
        raise AniListError from error


def _request(query, **variables):
    request = Request(
        "https://graphql.anilist.co",
        json.dumps({"query": query, "variables": variables}).encode(),
        {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "anime-tracker/1.0"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)["data"]
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        raise AniListError from error


def _cached(key, load):
    return _cached_with_age(key, load, MAX_AGE)[0]


def _cached_with_age(key, load, max_age):
    """Returns (data, fetched_at, ok). ok is False when a refresh failed and data is an old copy."""
    # shortcut: old rows are refreshed but never deleted, add a cleanup if the table gets big
    row = db.session.get(ApiCache, key)
    now = datetime.now(timezone.utc)
    fetched_at = row and row.fetched_at.replace(tzinfo=timezone.utc)
    if row and fetched_at > now - max_age:
        return row.data, fetched_at, True
    try:
        data = load()
    except AniListError:
        if row:
            return row.data, fetched_at, False  # old data beats an error page
        raise
    db.session.merge(ApiCache(key=key, data=data, fetched_at=now))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()  # another request saved the same key first
    return data, now, True
