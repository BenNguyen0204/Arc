"""Create any missing tables and columns. Safe to run again: it never changes or deletes existing data."""
from app import app
from app.models import db


def create():
    db.create_all()
    # create_all doesn't touch tables that already exist, so columns added later are listed here.
    if "release_status" not in {column["name"] for column in db.inspect(db.engine).get_columns("entries")}:
        db.session.execute(db.text("ALTER TABLE entries ADD COLUMN release_status TEXT"))
        db.session.commit()


if __name__ == "__main__":
    with app.app_context():
        create()
        print("Tables:", ", ".join(sorted(db.inspect(db.engine).get_table_names())))
