from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.dialects import postgresql, sqlite

# pre_ping: Neon drops idle connections, so check each one before using it.
db = SQLAlchemy(engine_options={"pool_pre_ping": True})


def timestamp(**kwargs):
    return db.Column(db.DateTime(timezone=True), **kwargs)


def insert(table):
    """An INSERT that can also say what to do when the row already exists."""
    return {"postgresql": postgresql, "sqlite": sqlite}[db.engine.dialect.name].insert(table)  # sqlite is for the tests


def created():
    return timestamp(nullable=False, server_default=db.func.now())


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.Text, nullable=False)
    password_hash = db.Column(db.Text, nullable=False)
    bio = db.Column(db.Text)
    # JPEG files. Deferred: only read when asked for, not with the user on every page.
    avatar = db.deferred(db.Column(db.LargeBinary))
    banner = db.deferred(db.Column(db.LargeBinary))
    avatar_at = timestamp()  # when it was uploaded; empty means there is no picture
    banner_at = timestamp()
    created_at = created()

    # "Ben" and "ben" count as the same name.
    __table_args__ = (db.Index("users_username_key", db.func.lower(username), unique=True),)

    @property
    def arc_count(self):
        return Collection.query.filter_by(user_id=self.id, deleted_at=None).count()


class Collection(db.Model):
    __tablename__ = "collections"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey("users.id"), nullable=False, index=True)
    name = db.Column(db.Text, nullable=False)
    category = db.Column(db.Text, nullable=False)  # anime / western
    cover_url = db.Column(db.Text)
    cover_color = db.Column(db.Text)
    created_at = created()
    deleted_at = timestamp()


# What progress counts for each type. Types that aren't here have no progress.
UNITS = {"anime": "episode", "movie": "episode", "manga": "chapter", "novel": "volume"}
# AniList statuses that mean more is still coming.
ONGOING = ("RELEASING", "NOT_YET_RELEASED")


def count_may_lag(type, release_status):
    """Chapters of a running manga are counted by MangaDex, which can be a few behind, so progress may go past them."""
    return type == "manga" and release_status in ("RELEASING", "HIATUS")


class Entry(db.Model):
    __tablename__ = "entries"
    __table_args__ = (db.CheckConstraint("rating BETWEEN 1 AND 10", name="rating_1_to_10"),)
    id = db.Column(db.Integer, primary_key=True)
    collection_id = db.Column(db.ForeignKey("collections.id"), nullable=False, index=True)
    source = db.Column(db.Text, nullable=False)  # anilist / tmdb / books
    external_id = db.Column(db.Text, nullable=False)
    type = db.Column(db.Text, nullable=False)  # anime / manga / novel / movie / tv / book
    title = db.Column(db.Text, nullable=False)
    season = db.Column(db.Integer)
    cover_url = db.Column(db.Text)
    status = db.Column(db.Text, nullable=False)
    rating = db.Column(db.Integer)
    progress = db.Column(db.Integer, nullable=False, server_default="0")
    progress_unit = db.Column(db.Text)  # episode / chapter / volume / book
    latest_released = db.Column(db.Integer)  # for anime, the total number of episodes; empty if not known
    release_status = db.Column(db.Text)  # from AniList: FINISHED / RELEASING / NOT_YET_RELEASED / CANCELLED / HIATUS
    note = db.Column(db.Text)
    deleted_at = timestamp()
    genres = db.relationship("EntryGenre", cascade="all, delete-orphan")

    @property
    def unit(self):
        """What progress counts, or None for types without progress."""
        return self.progress_unit or UNITS.get(self.type)

    @property
    def total(self):
        return 1 if self.type == "movie" else self.latest_released


class EntryGenre(db.Model):
    __tablename__ = "entry_genres"
    entry_id = db.Column(db.ForeignKey("entries.id"), primary_key=True)
    genre = db.Column(db.Text, primary_key=True)


class FeedPost(db.Model):
    """News about one title. Shared by everyone, so it has no user_id: news.news_for picks the ones a user should see."""
    __tablename__ = "feed_posts"
    __table_args__ = (db.Index("feed_posts_key", "source", "external_id", "kind", "number", unique=True),)
    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.Text, nullable=False)
    external_id = db.Column(db.Text, nullable=False)  # the title in someone's library that the news is about
    kind = db.Column(db.Text, nullable=False)  # new season / next episode / new chapters / new volumes
    number = db.Column(db.Integer, nullable=False)  # episode, chapter or volume; for a new season, its AniList id
    title = db.Column(db.Text, nullable=False)
    body = db.Column(db.Text)
    release_at = timestamp()  # empty if the exact day is not known
    when = db.Column(db.Text, nullable=False)  # out / upcoming
    created_at = created()


class PostRead(db.Model):
    __tablename__ = "post_reads"
    user_id = db.Column(db.ForeignKey("users.id"), primary_key=True)
    post_id = db.Column(db.ForeignKey("feed_posts.id"), primary_key=True)
    read_at = timestamp(nullable=False, server_default=db.func.now())


class Series(db.Model):
    """One story on Discover, all its seasons and films together. Shared by everyone. See series.py."""
    __tablename__ = "series"
    root_id = db.Column(db.Integer, primary_key=True, autoincrement=False)  # AniList id of its first show, or first film
    title = db.Column(db.Text, nullable=False)
    cover_url = db.Column(db.Text)
    first_id = db.Column(db.Text, nullable=False)  # AniList id of the first anime, for "Add to library"
    score = db.Column(db.Float, nullable=False)  # out of 10, the average of the parts that count, see series.py
    parts = db.Column(db.Integer, nullable=False)  # how many that are
    popularity = db.Column(db.Integer, nullable=False)  # of the best known part
    genres = db.Column(db.Text, nullable=False)  # "Action, Comedy", most common first
    started = db.Column(db.Text)  # when its newest part that is out started, such as "2026-10-03". Empty if unknown
    updated_at = timestamp(nullable=False)


class SeriesPart(db.Model):
    """Which series an AniList title belongs to, manga and light novels included."""
    __tablename__ = "series_parts"
    external_id = db.Column(db.Text, primary_key=True)
    root_id = db.Column(db.ForeignKey("series.root_id"), nullable=False, index=True)


class GenreList(db.Model):
    """How far a genre with few well known series was filled up with less known ones. Shared by everyone. See series.py."""
    __tablename__ = "genre_lists"
    genre = db.Column(db.Text, primary_key=True)
    next_page = db.Column(db.Integer)  # of AniList's list. Empty if there are no more
    updated_at = timestamp(nullable=False)


class HiddenSeries(db.Model):
    """A series someone is not interested in."""
    __tablename__ = "hidden_series"
    user_id = db.Column(db.ForeignKey("users.id"), primary_key=True)
    # Not a foreign key: the series table is filled again every day.
    root_anilist_id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    hidden_at = timestamp(nullable=False, server_default=db.func.now())


class HiddenGenre(db.Model):
    """A genre someone doesn't want to see."""
    __tablename__ = "hidden_genres"
    user_id = db.Column(db.ForeignKey("users.id"), primary_key=True)
    genre = db.Column(db.Text, primary_key=True)


class AnilistCache(db.Model):
    """AniList titles with the ids they link to, kept for 1 day while releasing or announced, else 7. Shared by everyone, so it has no user_id."""
    __tablename__ = "anilist_cache"
    anilist_id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    data = db.Column(db.JSON, nullable=False)
    fetched_at = timestamp(nullable=False)


class ApiCache(db.Model):
    """Public title data from outside APIs. Shared by everyone, so it has no user_id."""
    __tablename__ = "api_cache"
    key = db.Column(db.Text, primary_key=True)  # such as "search:<text>" or "checklist:<external ids>"
    data = db.Column(db.JSON, nullable=False)
    fetched_at = timestamp(nullable=False)
