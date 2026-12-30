"""Create any missing tables and columns. Safe to run again: it never changes or deletes existing data."""
from app import app
from app.models import FeedPost, db


def create():
    db.create_all()
    # create_all doesn't touch tables that already exist, so columns added later are listed here.
    for table, column, type in (
        ("entries", "release_status", "TEXT"),
        ("feed_posts", "number", "INTEGER NOT NULL"),  # nothing was saved in this table before it had a number
        ("feed_posts", "release_at", "TIMESTAMP WITH TIME ZONE"),
        ("series", "started", "TEXT"),
        ("users", "discover_sort", "TEXT"),
        ("users", "avatar", "BYTEA"),
        ("users", "banner", "BYTEA"),
        ("users", "avatar_at", "TIMESTAMP WITH TIME ZONE"),
        ("users", "banner_at", "TIMESTAMP WITH TIME ZONE"),
    ):
        if column not in {found["name"] for found in db.inspect(db.engine).get_columns(table)}:
            db.session.execute(db.text(f"ALTER TABLE {table} ADD COLUMN {column} {type}"))
            db.session.commit()
    for index in FeedPost.__table__.indexes:
        index.create(db.engine, checkfirst=True)


if __name__ == "__main__":
    with app.app_context():
        create()
        print("Tables:", ", ".join(sorted(db.inspect(db.engine).get_table_names())))
