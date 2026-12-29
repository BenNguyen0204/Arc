"""The Profile page's numbers, counted fresh from the database each time. Removed series and entries never count."""
from app.models import db

# Empty series count too, so this starts from collections. AVG and COUNT skip empty ratings.
TOTALS = db.text("""
    SELECT COUNT(DISTINCT collections.id) AS series,
           COUNT(entries.id) AS entries,
           COUNT(CASE WHEN entries.status = 'Completed' THEN 1 END) AS finished,
           COUNT(entries.rating) AS rated,
           AVG(entries.rating) AS average,
           COALESCE(SUM(CASE WHEN entries.type = 'manga' THEN entries.progress END), 0) AS chapters
    FROM collections
    LEFT JOIN entries ON entries.collection_id = collections.id AND entries.deleted_at IS NULL
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
""")

ENTRIES_PER_SCORE = db.text("""
    SELECT entries.rating, COUNT(*) AS entry_count
    FROM entries
    JOIN collections ON collections.id = entries.collection_id
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
      AND entries.deleted_at IS NULL
      AND entries.rating IS NOT NULL
    GROUP BY entries.rating
""")

ENTRIES_PER_TYPE = db.text("""
    SELECT entries.type, COUNT(*) AS entry_count
    FROM entries
    JOIN collections ON collections.id = entries.collection_id
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
      AND entries.deleted_at IS NULL
    GROUP BY entries.type
""")

# On a tie, the series with more rated entries wins.
TOP_SERIES = db.text("""
    SELECT collections.id, collections.name, collections.cover_url, collections.cover_color,
           AVG(entries.rating) AS average
    FROM collections
    JOIN entries ON entries.collection_id = collections.id
    WHERE collections.user_id = :user_id
      AND collections.deleted_at IS NULL
      AND entries.deleted_at IS NULL
      AND entries.rating IS NOT NULL
    GROUP BY collections.id
    ORDER BY average DESC, COUNT(*) DESC, LOWER(collections.name)
    LIMIT 3
""")


def stats_for(user_id):
    def rows(query):
        return db.session.execute(query, {"user_id": user_id}).all()

    return {
        "totals": rows(TOTALS)[0],
        "scores": {rating: count for rating, count in rows(ENTRIES_PER_SCORE)},
        "types": {type: count for type, count in rows(ENTRIES_PER_TYPE)},
        "top": rows(TOP_SERIES),
    }
