"""How many chapters of an ongoing manga are out. AniList doesn't know this until a manga has finished."""
import json
from http.client import HTTPException
from math import floor
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import anilist


def add_chapters_out(titles):
    """Sets "chapters_out" on each released manga: a number, or None if nobody knows. Never raises."""
    answering = True
    for title in titles:
        if title["type"] != "manga" or not title["released"]:
            continue
        title["chapters_out"] = title["latest_released"]
        if title["chapters_out"] is None and answering:
            try:
                title["chapters_out"] = anilist._cached(
                    f"chapters:{title['external_id']}", lambda: {"chapter": _latest_chapter(title)}
                )["chapter"]
            except anilist.AniListError:
                answering = False  # don't wait for a slow timeout once per manga


def _latest_chapter(title):
    found = _get("/manga?" + urlencode({"title": title["title"], "limit": 100}))["data"]
    # MangaDex stores the AniList id of each manga, so a similar name can't be picked by mistake.
    manga = next(
        (m for m in found if (m["attributes"].get("links") or {}).get("al") == title["external_id"]), None
    )
    if manga is None:
        return None
    volumes = _values(_get(f"/manga/{manga['id']}/aggregate")["volumes"])
    numbers = [c["chapter"] for v in volumes for c in _values(v["chapters"]) if c["chapter"] != "none"]
    return floor(max(map(float, numbers))) if numbers else None


def _values(group):
    # MangaDex sends a list instead of an object when a group is empty or numbered from 0.
    return group.values() if isinstance(group, dict) else group


def _get(path):
    request = Request("https://api.mangadex.org" + path, headers={"User-Agent": "anime-tracker/1.0"})
    try:
        with urlopen(request, timeout=5) as response:
            return json.load(response)
    except (OSError, HTTPException, ValueError) as error:
        raise anilist.AniListError from error
