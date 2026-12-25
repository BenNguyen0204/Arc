"""Create any missing tables. Safe to run again: it never changes or deletes existing ones."""
from app import app
from app.models import db

with app.app_context():
    db.create_all()
    print("Tables:", ", ".join(sorted(db.inspect(db.engine).get_table_names())))
