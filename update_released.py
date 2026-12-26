"""Save how many episodes, chapters or volumes there are, for AniList entries. Safe to run again."""
from app import anilist, app
from app.models import UNITS, Entry, db


def update():
    entries = Entry.query.filter(Entry.source == "anilist", Entry.type.in_(UNITS)).all()
    ids = sorted({entry.external_id for entry in entries})
    released = {}
    for start in range(0, len(ids), anilist.PAGE_SIZE):
        released.update(anilist.released_by_id(ids[start:start + anilist.PAGE_SIZE]))
    known = 0
    for entry in entries:
        latest = released.get(entry.external_id, {}).get(entry.type)
        if latest is not None:  # AniList doesn't know the number for ongoing series
            entry.latest_released = latest
            known += 1
    db.session.commit()
    return known, len(entries)


if __name__ == "__main__":
    with app.app_context():
        print("Total known for %d of %d entries" % update())
