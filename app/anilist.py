"""AniList search. Everything here returns titles in one shared format:
source, external_id, title, type, format (text such as "TV" or "Novel"), year, cover_url, cover_color, genres, latest_released,
release_status (AniList's status, such as RELEASING), released (False if it isn't out yet),
start_date (text such as "Oct 2027", or None)."""
import json
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from flask import g
from sqlalchemy.exc import IntegrityError

from app.models import ONGOING, AnilistCache, ApiCache, db, insert

MAX_AGE = timedelta(days=1)
FINISHED_AGE = timedelta(days=7)  # for titles that aren't releasing or still to come
FIELDS = "id type format status isAdult startDate { year month day } title { romaji english } coverImage { large color } genres episodes chapters volumes averageScore popularity"
NEXT_EPISODE = "nextAiringEpisode { episode airingAt }"
SEARCH = """query ($search: String) { Page(perPage: 30) {
  media(search: $search, isAdult: false, sort: SEARCH_MATCH) { %s } } }""" % FIELDS
# The title, its neighbours, and the ids of their neighbours. One level deeper is useless: AniList then
# answers with empty lists of links, which would look like "has no links".
WITH_LINKS = """%s relations { edges { relationType(version: 2) node { %s
    relations { edges { relationType(version: 2) node { id } } } } } }""" % ((f"{FIELDS} {NEXT_EPISODE}",) * 2)
RELATED = """query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, isAdult: false) { %s } } }""" % WITH_LINKS
POPULAR = """query ($popularity: Int, $page: Int) { Page(page: $page, perPage: 50) {
  media(type: ANIME, sort: SCORE_DESC, popularity_greater: $popularity, isAdult: false) { %s } } }""" % WITH_LINKS
IN_GENRE = POPULAR.replace("($", "($genres: [String], $").replace("(type", "(genre_in: $genres, type")
PAGE_SIZE = 50  # the most AniList allows
RELEASES = """query ($status: MediaStatus, $season: MediaSeason, $year: Int) { Page(perPage: 50) {
  media(type: ANIME, status: $status, season: $season, seasonYear: $year, sort: POPULARITY_DESC, isAdult: false) {
    %s %s } } }""" % (FIELDS, NEXT_EPISODE)
SEASONS = ["WINTER", "SPRING", "SUMMER", "FALL"]
# The AniList field that holds the total for each type. AniList leaves it empty while a series is ongoing.
TOTALS = {"anime": "episodes", "manga": "chapters", "novel": "volumes"}
GENRES_BY_ID = "query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids) { id genres } } }"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FORMATS = {"TV_SHORT": "TV short", "MOVIE": "Movie", "SPECIAL": "Special",
           "MANGA": "Manga", "NOVEL": "Novel", "ONE_SHOT": "One-shot"}
# Same story only: spin-offs, side stories, recaps, CHARACTER and OTHER links are left out.
SAME_SERIES = {"PREQUEL", "SEQUEL", "SOURCE", "ADAPTATION"}
# Links towards the main story. AniList uses PARENT on a side story, spin-off or recap to point at the main one.
UPWARD = {"PREQUEL", "PARENT", "SOURCE"}
SHOWS = {"TV", "ONA"}
# shortcut: listed by hand, add any other anthology that shows up. Blue Literature Series retells famous books,
# so the films AniList links to it are other people's versions of those books.
ANTHOLOGIES = {7193}
# Where AniList's links group titles wrongly. Same story (sequel, recap, retelling, remake): one series. Other main
# characters or another story: separate, even in the same world. Each line is the AniList id of the first title of a
# show or set of films: the id of the title it belongs to, or None for a series of its own. Its sequels come along.
BELONGS_TO = {
    # Merged
    151117: 2246,  # Mononoke The Movie: same medicine seller as Mononoke
    20713: 10588,  # Persona 4 the Golden: retells Persona 4 the Animation
    79: 31788,  # SHUFFLE!: with its manga, where its recap Shuffle! Memories already is
    98469: 237,  # Eureka Seven Hi-Evolution: retells Eureka Seven
    101090: 9756,  # Madoka Magica Concept Movie: same characters as Madoka Magica
    20628: 820,  # Legend of the Galactic Heroes: Die Neue These: remake
    12029: 1650,  # Yamato 2199: remake of Yamato
    114811: 552,  # Digimon Adventure (2020): retells the first one with the same children
    # Kept apart
    8888: None,  # Code Geass: Akito the Exiled: other main characters
    20371: 61105,  # Sekai Ichi Hatsukoi, Yokozawa film: about another character, so with its own novel
    18245: None,  # White Album 2: other characters and story
    195539: None,  # Cyberpunk: Edgerunners 2: other main characters
    5962: 40600,  # Beyblade: Metal Fusion: other characters, so with its own manga
    21584: None,  # Love Live! Sunshine!!: another group
    113970: None,  # Love Live! Nijigasaki: another group
    114979: None,  # Love Live! Superstar!!: another group
    194167: None,  # Love Live! Hasunosora: another group
    20693: None,  # Idolmaster Cinderella Girls: another group
    120755: None,  # Idolmaster Million Live!: another group
    98310: None,  # Idolmaster SideM: another group
    162889: None,  # Idolmaster Shiny Colors: another group
    21056: None,  # Ghost in the Shell Arise: another story than Stand Alone Complex
    17187: 21056,  # Ghost in the Shell Arise, the films: with the Arise show
}
UNRELATED = {"CHARACTER", "OTHER"}
MAIN_FORMATS = {"TV", "MANGA", "NOVEL"}


class AniListError(Exception):
    retry_after = None  # seconds, if AniList said how long to wait


def search(text):
    text = " ".join(text.lower().split())[:100]
    return _cached(f"search:v3:{text}", lambda: [title(m) for m in _fetch(SEARCH, search=text) if _is_entry(m)])


def titles(external_ids, fresh=False):
    """The titles with these ids. Ones AniList doesn't have are left out. fresh skips the saved copies."""
    return [title(media) for media in _lookup([int(id) for id in external_ids], fresh).values() if _is_entry(media)]


def library_news(external_ids):
    """For the news check: {id: (title, next episode or None, [titles of its anime sequels])}."""
    try:
        # Finished titles are asked about daily here too, or a new season could be noticed a week late.
        found = _lookup([int(id) for id in external_ids], finished_age=MAX_AGE)
        due = [id for id, media in found.items() if _episode_is_due(media)]
        if due:
            found |= _lookup(due, fresh=True)
        sequels = {id: _linked([media], set(), lambda type: type == "SEQUEL") for id, media in found.items()}
        linked = _lookup(sorted({id for ids in sequels.values() for id in ids}))
    finally:
        save_lookups()  # after an error too, so the next try has less to fetch
    return {
        str(id): (title(media), _next_episode(media), [
            title(linked[s]) for s in sequels[id] if s in linked and linked[s]["type"] == "ANIME" and _is_entry(linked[s])
        ])
        for id, media in found.items()
    }


def _episode_is_due(media):
    """True if the saved copy's next episode has aired since, so AniList now knows a newer one."""
    if media["type"] != "ANIME" or media.get("status") not in ONGOING:
        return False
    if "nextAiringEpisode" not in media:  # saved before next episodes were stored
        return True
    next = _next_episode(media)
    return next is not None and next["airs_at"] <= time.time()


def _next_episode(media):
    next = media.get("nextAiringEpisode")
    return next and {"number": next["episode"], "airs_at": next["airingAt"]}


def nearest(external_id, owned):
    """Ids from `owned` linked to this title, or else to the closest title above it.

    Stops at the first match, so a new season of a series you have never walks to the root.
    """
    for media_found in _upward(external_id):
        linked = {str(id) for id in _linked(media_found, set(), lambda type: type not in UNRELATED)}
        if linked & owned:
            return linked & owned
    return set()


def _upward(external_id):
    """Yields the title, then what each hop towards the main story finds, for at most 6 hops."""
    seen, step = {int(external_id)}, [int(external_id)]
    for _ in range(7):  # the title itself, then 6 hops
        if not step:
            return
        media_found = list(_lookup(step[:PAGE_SIZE]).values())
        yield media_found
        step = _above(media_found, seen)


def _above(media_found, seen):
    """Ids one hop towards the main story that aren't in `seen` yet. Adds them to `seen`.

    A film that retells a show often only has an ALTERNATIVE link to it, so that one is followed from a film to a show.
    A one-episode special does the same if it retells exactly one show, like the one between Steins;Gate and Steins;Gate 0.
    Not if it has a prequel or parent, and never between shows: that would make all of Fate one series.
    """
    above = _linked(media_found, seen, lambda type: type in UPWARD)
    by_hand = {BELONGS_TO.get(media["id"]) for media in media_found} - {None} - seen
    seen |= by_hand
    above += by_hand
    shows = []
    for media in media_found:
        special = media["format"] in ("OVA", "SPECIAL") and media.get("episodes") == 1
        if not (special or media["format"] == "MOVIE") or any(
            edge["relationType"] in ("PREQUEL", "PARENT") for edge in media["relations"]["edges"]
        ):
            continue
        versions = _lookup(_linked([media], set(), lambda type: type == "ALTERNATIVE"))
        retold = [id for id, version in versions.items() if version["format"] in SHOWS]
        if not special or len(retold) == 1:
            shows += [id for id in retold if id not in seen and id not in ANTHOLOGIES and id not in shows]
    seen.update(shows)
    return above + shows


def franchise_root(external_id):
    """The title a series should be named after, such as One Piece for ONE PIECE FAN LETTER. None if not found.

    Follows links upward for at most 6 hops, then takes the earliest TV series, manga or light novel.
    """
    found = [media for media_found in _upward(external_id) for media in media_found if _is_entry(media)]
    main = [media for media in found if media["format"] in MAIN_FORMATS] or found
    return title(min(main, key=start)) if main else None


def popular_ids(popularity):
    """Ids of every anime that more than this many AniList users have in their list."""
    ids, page = [], 1
    while True:
        fetched = _fetch(POPULAR, popularity=popularity, page=page)
        _remember(fetched)
        ids += [media["id"] for media in fetched if _is_entry(media)]
        if len(fetched) < PAGE_SIZE:  # a short page is the last one
            break
        page += 1
    if not ids:
        raise AniListError("empty list")
    return ids


def genre_ids(genre, popularity, page):
    """One page of a genre's best anime that more than this many users have. Returns (ids, next page or None)."""
    fetched = _fetch(IN_GENRE, genres=[genre], popularity=popularity, page=page)
    _remember(fetched)
    return [media["id"] for media in fetched if _is_entry(media)], page + 1 if len(fetched) == PAGE_SIZE else None


def franchises(ids, also=()):
    """Groups these titles by franchise_root and finds the other parts. Returns [(root, [every part])], as AniList data.

    Titles in `also` are only put in a group if one of `ids` made it.
    """
    roots, step = {}, sorted({*ids, *also, *BELONGS_TO})
    seen, wanted = set(step), None
    # shortcut: at most 8 links away from the titles asked for, raise if a very long series misses parts
    for _ in range(8):
        # Everything above these titles, 50 per request. After this franchise_root only reads from memory.
        above, up = set(step), step
        for _ in range(7):
            up = _above(_lookup(up).values(), above)
        for id in step:
            root = franchise_root(id)
            roots[id] = root and int(root["external_id"])
        wanted = wanted or {roots[id] for id in ids} - {None}
        step = _linked(_lookup([id for id in step if roots[id] in wanted]).values(), seen, lambda type: type not in UNRELATED)
        step = [id for id, media in _lookup(step).items() if _is_entry(media)]  # music videos are never a part
        if not step:
            break
    # The root of a title can have a root of its own. Then both groups are one series.
    for id, root in roots.items():
        passed = set()
        while roots.get(root, root) not in (root, None) and root not in passed:
            passed.add(root)
            root = roots[root]
        if roots[id] in wanted:
            wanted.add(root)
        roots[id] = root
    # franchise_root gives up after 6 hops, so a long story can end up with two roots. A prequel or sequel joins them.
    for id in list(roots):
        if roots[id] not in wanted:
            continue
        for other in _linked(_lookup([id]).values(), set(), lambda type: type in ("PREQUEL", "SEQUEL")):
            if roots.get(other) in wanted and roots[other] != roots[id]:
                pair = _lookup([roots[id], roots[other]])
                keep, gone = sorted(pair, key=lambda root: start(pair[root]))
                roots = {part: keep if root == gone else root for part, root in roots.items()}
    parts = {}
    for id, root in roots.items():
        if root in wanted:
            parts.setdefault(root, []).append(id)
    known = _lookup([id for group in parts.values() for id in group])
    # Copies saved before scores were stored
    known |= _lookup([id for id, media in known.items() if "averageScore" not in media], fresh=True)
    return [(_lookup([root])[root], [known[id] for id in group if id in known]) for root, group in parts.items()]


def related_ids(external_id):
    """Ids of everything in the same franchise as this root, side stories and spin-offs included."""
    ids = {int(title["external_id"]) for title in _find_series(int(external_id))}
    _linked(_lookup(list(ids)).values(), ids, lambda type: type not in UNRELATED)
    return {str(id) for id in ids}


def checklist(external_ids):
    """Everything you could track in a series that holds these titles, oldest first."""
    return _cached("checklist:" + ",".join(sorted(external_ids)), lambda: _find_checklist(external_ids))


def _find_checklist(external_ids):
    try:
        found = {title["external_id"]: title for title in titles(external_ids)}
        # From the titles themselves too: the second film of a pair isn't linked to the show the first one leads to.
        starts = {int(id) for id in found} | {int(franchise_root(id)["external_id"]) for id in found}
        for start_id in starts:
            found.update({title["external_id"]: title for title in _find_series(start_id)})
    finally:
        save_lookups()
    return sorted(found.values(), key=lambda t: t["year"] or 9999)


def genres_by_id(external_ids):
    """Genres for titles already saved: {external_id: [genre, ...]}. For scripts/backfill_genres.py."""
    return {
        str(media["id"]): media["genres"]
        for media in _fetch(GENRES_BY_ID, ids=[int(i) for i in external_ids])
    }


def anime_genres():
    """Genre names for the filter. Empty if AniList failed and none are saved."""
    return _cached_list("genres:anime", _load_genres)[0]


def airing_this_season():
    """Most popular anime airing now that started this season. Returns (rows, updated_at, ok) and never raises.

    ok is False when AniList failed: rows are then the last saved list, or empty if there is none.
    Each row is the shared title format plus next_episode: {number, airs_at (seconds since 1970)}, or None.
    """
    return _cached_list("releases:airing", _load_airing, hours=6)


def coming_soon():
    """Most popular anime that aren't out yet, in the same format as airing_this_season."""
    return _cached_list("releases:soon", lambda: _load_releases(status="NOT_YET_RELEASED"), hours=6)


def _load_airing():
    now = datetime.now(timezone.utc)
    # By calendar quarter. AniList files December starts under winter, but most shows on air then are fall ones.
    return _load_releases(status="RELEASING", season=SEASONS[(now.month - 1) // 3], year=now.year)


def _load_releases(**filters):
    rows = []
    for media in _fetch(RELEASES, **filters):
        if _is_entry(media):
            rows.append({**title(media), "next_episode": _next_episode(media)})
    if not rows:
        raise AniListError("empty list")
    return rows[:30]


def _load_genres():
    # Adult titles are left out everywhere, so this genre would always be empty.
    genres = [g for g in _request("query { GenreCollection }")["GenreCollection"] if g != "Hentai"]
    if not genres:
        raise AniListError("no genres")
    return genres


_top_retry_at = 0


def _cached_list(key, load, hours=12):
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
        return _cached_with_age(key, load_unless_waiting, timedelta(hours=hours))
    except AniListError:
        return [], None, False


def _find_series(first_id):
    """The title itself plus its seasons, manga and light novels, oldest first."""
    # A title only links to its direct neighbours, so follow the links step by step.
    seen, step, found = {first_id}, [first_id], []
    # shortcut: at most 8 steps of 50 titles, raise if a very long series comes back incomplete
    for _ in range(8):
        if not step:
            break
        media_found = list(_lookup(step[:PAGE_SIZE]).values())
        found += [title(media) for media in media_found if _is_entry(media)]
        step = _linked(media_found, seen, lambda type: type in SAME_SERIES)
    return sorted(found, key=lambda t: t["year"] or 9999)


def _linked(media_found, seen, wanted):
    """Ids these titles link to that aren't in `seen` yet. Adds them to `seen`."""
    linked = []
    for media in media_found:
        for edge in media["relations"]["edges"]:
            if wanted(edge["relationType"]) and edge["node"]["id"] not in seen and not _kept_apart(media["id"], edge):
                seen.add(edge["node"]["id"])
                linked.append(edge["node"]["id"])
    return linked


def _kept_apart(id, edge):
    """True for a link that BELONGS_TO overrules, seen from either end."""
    other, up = edge["node"]["id"], edge["relationType"] in UPWARD
    either = edge["relationType"] == "ALTERNATIVE"  # the same from both ends
    return (
        (up or either) and id in BELONGS_TO and BELONGS_TO[id] != other
        or not up and other in BELONGS_TO and BELONGS_TO[other] != id
    )


def _lookup(ids, fresh=False, finished_age=FINISHED_AGE):
    """{id: AniList data with links}. Ids AniList doesn't show are left out.

    Looks in this request's memory, then in the database, then asks AniList, whose answer also brings the
    direct neighbours. "Not found" is remembered too. Call save_lookups() afterwards to keep the answers.
    """
    known = g.setdefault("anilist_known", {})
    missing = [id for id in ids if fresh or id not in known]
    old = {}
    if missing:
        now = datetime.now(timezone.utc)
        for row in AnilistCache.query.filter(AnilistCache.anilist_id.in_(missing)):
            max_age = MAX_AGE if row.data.get("status") in ONGOING else finished_age
            is_new = row.fetched_at.replace(tzinfo=timezone.utc) > now - max_age and not fresh
            (known if is_new else old)[row.anilist_id] = row.data
        missing = [id for id in missing if fresh or id not in known]
    while missing:
        batch, missing = missing[:PAGE_SIZE], missing[PAGE_SIZE:]
        try:
            fetched = _fetch(RELATED, ids=batch)
        except AniListError:
            if not all(id in old for id in batch):
                raise
            known.update({id: old[id] for id in batch})  # old data beats an error page
            continue
        new = _remember(fetched, batch)
        missing = [id for id in missing if id not in new]  # may have come along as a neighbour
    return {id: known[id] for id in ids if "hidden" not in known[id]}


def _remember(fetched, asked=()):
    """Keeps these titles, and the neighbours that came with them, for this request. Returns them by id."""
    neighbours = [edge["node"] for media in fetched for edge in media["relations"]["edges"]]
    fetched = [m for m in neighbours if "relations" in m and not m["isAdult"]] + fetched
    new = {id: {"id": id, "hidden": True} for id in asked} | {media["id"]: _short(media) for media in fetched}
    g.setdefault("anilist_known", {}).update(new)
    g.setdefault("anilist_unsaved", {}).update(new)
    return new


def save_lookups():
    """Saves this request's AniList answers, and commits. Everything goes in one statement, because the
    database is far away: one trip per title took most of the time of adding something."""
    unsaved = g.get("anilist_unsaved")
    if not unsaved:
        return
    now = datetime.now(timezone.utc)
    # Sorted, so two requests saving the same titles can't lock each other out.
    rows = insert(AnilistCache).values(
        [{"anilist_id": id, "data": unsaved[id], "fetched_at": now} for id in sorted(unsaved)]
    )
    db.session.execute(rows.on_conflict_do_update(
        index_elements=["anilist_id"], set_={"data": rows.excluded.data, "fetched_at": rows.excluded.fetched_at}
    ))
    db.session.commit()
    unsaved.clear()


def _short(media):
    """Keeps only the ids of linked titles."""
    edges = [{"relationType": e["relationType"], "node": {"id": e["node"]["id"]}} for e in media["relations"]["edges"]]
    return {**media, "relations": {"edges": edges}}


def start(media):
    date = media["startDate"]
    return date["year"] or 9999, date.get("month") or 13, date.get("day") or 32


def _is_entry(media):
    return media["format"] != "MUSIC"  # trailers and music videos


def title(media):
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
        "format": FORMATS.get(media["format"], media["format"]) or kind.title(),  # AniList may not know it yet
        "year": media["startDate"]["year"],
        "cover_url": media["coverImage"]["large"],
        "cover_color": media["coverImage"]["color"],
        "genres": media["genres"],
        "latest_released": 1 if kind == "movie" else media.get(TOTALS.get(kind)),
        "release_status": media.get("status"),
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
    pace = g.get("anilist_pace")  # seconds between requests, set by the background jobs in series.py
    if not pace:
        return _ask(query, **variables)
    db.session.commit()  # so no database transaction stays open while waiting
    time.sleep(pace)
    try:
        return _ask(query, **variables)
    except AniListError as error:
        time.sleep(error.retry_after or 65)  # wait out its limit, then try once more
        return _ask(query, **variables)


def _ask(query, **variables):
    request = Request(
        "https://graphql.anilist.co",
        json.dumps({"query": query, "variables": variables}).encode(),
        {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "anime-tracker/1.0"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)["data"]
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        failure = AniListError()
        if isinstance(error, HTTPError) and error.code == 429 and (error.headers.get("Retry-After") or "").isdigit():
            failure.retry_after = min(int(error.headers["Retry-After"]) + 1, 120)
        raise failure from error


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
