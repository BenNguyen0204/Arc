"""Refresh the total (episodes, chapters or volumes) and release status of AniList entries. Safe to run again."""
from app import anilist, app
from app.models import Entry, db


def update():
    entries = Entry.query.filter_by(source="anilist").all()
    titles = {title["external_id"]: title for title in anilist.titles({entry.external_id for entry in entries}, fresh=True)}
    anilist.save_lookups()
    found = 0
    for entry in entries:
        title = titles.get(entry.external_id)
        if title is None:
            continue
        found += 1
        entry.release_status = title["release_status"]
        if title["latest_released"] is not None:  # AniList doesn't know the total of ongoing series
            entry.latest_released = title["latest_released"]
    db.session.commit()
    return found, len(entries)


if __name__ == "__main__":
    with app.app_context():
        print("Refreshed %d of %d entries" % update())
