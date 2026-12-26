"""One-time fix: name each series after its main title, and merge series that belong together.

Prints the plan first and changes nothing until you type yes.
"""
from collections import Counter

from app import anilist, app
from app.models import Collection, Entry, User, db


def active_entries(collection_id):
    return Entry.query.filter_by(collection_id=collection_id, deleted_at=None).order_by(Entry.id)


def make_plan(user_id):
    """A list of (series to keep, its main title, series to merge into it), only where something changes."""
    groups = {}
    for collection in Collection.query.filter_by(user_id=user_id, deleted_at=None).order_by(Collection.id).all():
        ids = [entry.external_id for entry in active_entries(collection.id).filter_by(source="anilist")]
        roots = [root for root in map(anilist.franchise_root, ids) if root]
        if not roots:
            continue
        # A series with mixed entries goes with most of them.
        root_id = Counter(root["external_id"] for root in roots).most_common(1)[0][0]
        root = next(root for root in roots if root["external_id"] == root_id)
        groups.setdefault(root["external_id"], (root, []))[1].append(collection)
    return [
        (keep, root, others)
        for root, (keep, *others) in groups.values()
        if others or (keep.name, keep.cover_url) != (root["title"], root["cover_url"])
    ]


def describe(plan):
    lines = []
    for keep, root, others in plan:
        if keep.name != root["title"]:
            lines.append(f'Rename "{keep.name}" to "{root["title"]}"')
        if keep.cover_url != root["cover_url"]:
            lines.append(f'New poster for "{root["title"]}"')
        for other in others:
            count = active_entries(other.id).count()
            lines.append(f'Merge "{other.name}" ({count} {"entry" if count == 1 else "entries"}) into "{root["title"]}"')
    return lines


def apply(plan):
    for keep, root, others in plan:
        keep.name, keep.cover_url, keep.cover_color = root["title"], root["cover_url"], root["cover_color"]
        for other in others:
            for entry in active_entries(other.id):
                entry.collection_id = keep.id
            other.deleted_at = db.func.now()  # hidden, not deleted, like everywhere else
    db.session.commit()


def main():
    plan = []
    for user in User.query.order_by(User.id).all():
        user_plan = make_plan(user.id)
        anilist.save_lookups()
        if user_plan:
            print(f"\n{user.username}:")
            print("\n".join(f"  - {line}" for line in describe(user_plan)))
        plan += user_plan
    if not plan:
        print("Nothing to fix.")
    elif input("\nApply all of this? Type yes: ").strip().lower() == "yes":
        apply(plan)
        print("Done.")
    else:
        print("Nothing was changed.")


if __name__ == "__main__":
    with app.app_context():
        try:
            main()
        except anilist.AniListError:
            anilist.save_lookups()
            print("AniList isn't answering, so nothing was changed. Try again in a minute; finished lookups are kept.")
