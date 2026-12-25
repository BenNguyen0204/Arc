"""Save genres for AniList entries added before genres were stored. Safe to run again."""
from app import anilist, app
from app.models import Entry, EntryGenre, db


def backfill():
    entries = Entry.query.filter(Entry.source == "anilist", ~Entry.genres.any()).all()
    ids = sorted({entry.external_id for entry in entries})
    genres = {}
    for start in range(0, len(ids), anilist.PAGE_SIZE):
        genres.update(anilist.genres_by_id(ids[start:start + anilist.PAGE_SIZE]))
    for entry in entries:
        entry.genres = [EntryGenre(genre=genre) for genre in genres.get(entry.external_id, [])]
    db.session.commit()
    return len(entries)


if __name__ == "__main__":
    with app.app_context():
        print("Entries checked:", backfill())
