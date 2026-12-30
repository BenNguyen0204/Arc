"""News about the titles in people's libraries: finding it (every hour) and picking what one user should see."""
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

from apscheduler.schedulers.background import BackgroundScheduler

from app import anilist, app, mangadex, series
from app.models import Collection, Entry, FeedPost, PostRead, db, insert

SEASON, EPISODE, CHAPTERS, VOLUMES = "new season", "next episode", "new chapters", "new volumes"
READING_KINDS = {"manga": CHAPTERS, "novel": VOLUMES}


# Finding news

def library_entries():
    # Plain rows, not Entry objects: those would each be loaded again after every commit.
    return db.session.query(
        Collection.user_id, Entry.id, Entry.external_id, Entry.type, Entry.status, Entry.progress,
        Entry.latest_released, Entry.release_status,
    ).join(Collection).filter(Entry.source == "anilist")


def refresh(entries, titles):
    """Saves new totals and release statuses in one statement, without committing. Returns {entry id: total}."""
    new = {}
    for entry in entries:
        title, total = titles.get(entry.external_id), entry.latest_released
        if title is None:
            continue
        if title["latest_released"] is not None:  # AniList doesn't know the total of ongoing series
            total = title["latest_released"]
        elif title.get("chapters_out"):
            total = max(title["chapters_out"], total or 0)
        new[entry.id] = total, title["release_status"]
    changed = {e.id: new[e.id] for e in entries if e.id in new and new[e.id] != (e.latest_released, e.release_status)}
    if changed:
        def values(column, position):
            return db.case({id: pair[position] for id, pair in changed.items()}, value=Entry.id, else_=column)

        db.session.execute(
            db.update(Entry).where(Entry.id.in_(changed)).values(
                latest_released=values(Entry.latest_released, 0), release_status=values(Entry.release_status, 1)
            ),
            execution_options={"synchronize_session": False},
        )
    return {id: total for id, (total, _) in new.items()}


def update():
    """Asks AniList again about every entry, removed ones too. Returns (entries found, entries)."""
    entries = library_entries().all()
    titles = {t["external_id"]: t for t in anilist.titles({e.external_id for e in entries}, fresh=True)}
    anilist.save_lookups()
    refresh(entries, titles)
    db.session.commit()
    return sum(e.external_id in titles for e in entries), len(entries)


def check():
    """Refreshes every title in any library and saves the news about it. Returns how many posts are new.

    Safe to run again: a post that exists is updated, never added twice.
    """
    entries = library_entries().filter(Entry.deleted_at.is_(None), Collection.deleted_at.is_(None)).all()
    ids = sorted({e.external_id for e in entries})
    found = anilist.library_news(ids)
    reading = {e.external_id for e in entries if e.status == "Reading"}
    mangadex.add_chapters_out([found[id][0] for id in ids if id in found and id in reading])
    totals = refresh(entries, {id: title for id, (title, _, _) in found.items()})

    known = {tuple(row) for row in db.session.query(FeedPost.external_id, FeedPost.kind, FeedPost.number).filter(
        FeedPost.source == "anilist", FeedPost.external_id.in_(ids)
    )}
    owned = {(e.user_id, e.external_id) for e in entries}
    posts = {}

    def post(kind, number, title, when="upcoming", body=None, release_at=None):
        posts[entry.external_id, kind, number] = {
            "source": "anilist", "external_id": entry.external_id, "kind": kind, "number": number,
            "title": title["title"], "body": body, "when": when, "release_at": release_at,
        }

    for entry in entries:
        if entry.external_id not in found:
            continue
        title, next, sequels = found[entry.external_id]
        for sequel in sequels:
            number = int(sequel["external_id"])
            if (entry.user_id, sequel["external_id"]) in owned:
                continue
            if not sequel["released"]:
                date = sequel["start_date"]
                post(SEASON, number, sequel, body=f"Starts {date}" if date else "Date not announced")
            elif (entry.external_id, SEASON, number) in known and sequel["release_status"] in ("RELEASING", "FINISHED"):
                post(SEASON, number, sequel, when="out", body="Out now")  # it was announced before
        if next and entry.status == "Watching":
            post(EPISODE, next["number"], title, release_at=datetime.fromtimestamp(next["airs_at"], timezone.utc))
        kind, total = READING_KINDS.get(entry.type), totals[entry.id]
        if kind and entry.status == "Reading" and (total or 0) > entry.progress:
            post(kind, total, title, when="out")

    if posts:
        # Sorted, so two checks at once can't lock each other out.
        rows = insert(FeedPost).values([posts[key] for key in sorted(posts)])
        db.session.execute(rows.on_conflict_do_update(
            index_elements=["source", "external_id", "kind", "number"],
            set_={column: rows.excluded[column] for column in ("title", "body", "when", "release_at")},
        ))
    db.session.commit()
    return len(posts.keys() - known)


# Running it every hour

_scheduler = BackgroundScheduler(timezone="UTC")
_starting = threading.Lock()


def start_hourly_check():
    """Checks now and then every hour, for as long as the app runs. Calling it again does nothing."""
    # shortcut: each server process checks for itself. Posts can't double, but AniList is asked more often;
    # with several processes, set NEWS_JOB=off and run scripts.check_news from the host's own scheduler.
    with _starting:
        if not _scheduler.running:
            for job in (_check_quietly, _refresh_series_quietly):
                _scheduler.add_job(job, "interval", hours=1, next_run_time=datetime.now(timezone.utc))
            _scheduler.start()


def _check_quietly():
    with app.app_context():
        try:
            check()
        except anilist.AniListError:
            app.logger.warning("AniList isn't answering, so there was no news check. Trying again in an hour.")


def _refresh_series_quietly():
    """The lists on Discover and Recommend, once a day. Asked every hour, so a failed try is soon repeated."""
    with app.app_context():
        try:
            series.refresh_if_old()
        except anilist.AniListError:
            app.logger.warning("AniList isn't answering, so Discover keeps its old list. Trying again in an hour.")


# Showing it

def news_for(user_id):
    """What this user sees: posts (newest first), unread (a count), waiting (unread chapters), coming (soonest first)."""
    entries = db.session.query(Entry, Collection).join(Collection).filter(
        Collection.user_id == user_id, Collection.deleted_at.is_(None), Entry.deleted_at.is_(None)
    )
    owned = entries.filter(Entry.source == "anilist").with_entities(Entry.external_id)
    rows = (
        entries.join(FeedPost, db.and_(FeedPost.source == Entry.source, FeedPost.external_id == Entry.external_id))
        .outerjoin(PostRead, db.and_(PostRead.post_id == FeedPost.id, PostRead.user_id == user_id))
        .filter(db.or_(
            db.and_(FeedPost.kind == SEASON, db.cast(FeedPost.number, db.Text).notin_(owned)),
            db.and_(FeedPost.kind == EPISODE, Entry.status == "Watching", FeedPost.number > Entry.progress),
            db.and_(FeedPost.kind.in_((CHAPTERS, VOLUMES)), Entry.status == "Reading",
                    FeedPost.number > Entry.progress, FeedPost.number <= Entry.latest_released),
        ))
        .order_by(FeedPost.created_at.desc(), FeedPost.id.desc())
        .with_entities(FeedPost, Entry, Collection, PostRead.post_id)
    )
    now, posts, seen = datetime.now(timezone.utc), [], set()
    for post, entry, series, read_id in rows:
        # Once per series: two seasons can lead to the same sequel, and chapter 142 replaces the post about 141.
        key = series.id, post.kind, post.external_id if post.kind in (CHAPTERS, VOLUMES) else post.number
        if post.kind == EPISODE:
            key += (post.external_id,)
        if key in seen:
            continue
        seen.add(key)
        release_at = post.release_at and post.release_at.replace(tzinfo=post.release_at.tzinfo or timezone.utc)
        posts.append(SimpleNamespace(
            id=post.id, kind=post.kind, number=post.number, title=post.title, body=post.body, series=series,
            entry=entry, new=post.number - entry.progress, unread=read_id is None, created_at=post.created_at,
            release_at=release_at, out=post.when == "out" or (release_at is not None and release_at <= now),
        ))
    waiting = [
        SimpleNamespace(entry=entry, series=series, new=entry.latest_released - entry.progress)
        for entry, series in entries.filter(
            Entry.type.in_(READING_KINDS), Entry.status == "Reading", Entry.latest_released > Entry.progress
        ).order_by(Collection.name, Entry.id)
    ]
    no_date = datetime.max.replace(tzinfo=timezone.utc)
    return SimpleNamespace(
        posts=posts, unread=sum(post.unread for post in posts), waiting=waiting,
        coming=sorted((post for post in posts if not post.out), key=lambda post: post.release_at or no_date),
    )


def post_ids(posts):
    """Ids of these posts, and of any other post about the same new seasons."""
    seasons = [post.number for post in posts if post.kind == SEASON]
    same = db.session.query(FeedPost.id).filter(FeedPost.kind == SEASON, FeedPost.number.in_(seasons))
    return {post.id for post in posts} | {id for id, in same}


def listed_ids(show, titles):
    """Post ids for titles on All releases. Those aren't news, so each gets a post of its own kind the first time.

    news_for never shows that kind, so it can't end up in the badge.
    """
    if not titles:
        return set()
    db.session.execute(insert(FeedPost).values([
        {"source": title["source"], "external_id": title["external_id"], "kind": f"list {show}", "number": 0,
         "title": title["title"], "when": "upcoming" if show == "soon" else "out"} for title in titles
    ]).on_conflict_do_nothing())
    return {id for id, in db.session.query(FeedPost.id).filter(
        FeedPost.kind == f"list {show}", FeedPost.external_id.in_([title["external_id"] for title in titles])
    )}


def seen_titles(user_id, show):
    """AniList ids this user has ticked in one list of All releases."""
    return {id for id, in db.session.query(FeedPost.external_id).join(PostRead).filter(
        PostRead.user_id == user_id, FeedPost.kind == f"list {show}"
    )}


def set_seen(user_id, ids, seen=True):
    if seen and ids:
        rows = insert(PostRead).values([{"user_id": user_id, "post_id": id} for id in sorted(ids)])
        db.session.execute(rows.on_conflict_do_nothing())
    elif ids:
        db.session.execute(db.delete(PostRead).where(PostRead.user_id == user_id, PostRead.post_id.in_(ids)))
    db.session.commit()
