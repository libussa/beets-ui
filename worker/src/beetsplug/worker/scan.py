"""Look over the whole library for what is missing, or in it by accident.

Only reads. The result is a finding to look at, and nothing here repairs it.
"""

import json
import os
import time
from collections import defaultdict
from pathlib import Path
from threading import Lock, Thread
from uuid import UUID

from beets import logging
from beets.metadata_plugins import get_metadata_source
from beetsplug.inbox import AUDIO, FEED, now, publish
from beetsplug.worker.library import (
    ALBUMS,
    connect,
    lacking,
    letters,
    located,
    provider,
    shown,
    size,
    summary,
)
from beetsplug.worker.refresh import linked

log = logging.getLogger("beets")
RESULT = "scan"  # Without .json, as it is no import report
LISTED = 500  # Folders named in a result


class Unavailable(Exception):
    pass


class Scan:
    """Runs one scan at a time beside the imports, and keeps the last result."""

    def __init__(self, lib, age):
        self.lib = lib
        self.age = age  # Seconds. Newer files may belong to a running import.
        self.lock = Lock()
        self.running = False
        self.error = None

    def start(self):
        with self.lock:
            if self.running:
                return
            self.running = True
        Thread(target=self.run, daemon=True).start()

    def run(self):
        error = None
        try:
            publish(RESULT, scan(self.lib, self.age))
        except Unavailable:
            error = "music_unavailable"
        except Exception as problem:  # noqa: BLE001 - it must be able to run again
            log.warning(f"Could not scan the library ({type(problem).__name__})")
            error = "scan_failed"
        self.error = error
        self.running = False

    def read(self):
        running, error = self.running, self.error
        try:
            result = json.loads((FEED / RESULT).read_bytes())
        except (OSError, ValueError):
            result = None
        return {"running": running, "error": error, "result": result}


def rows(lib):
    with connect(lib) as db:
        db.execute("BEGIN")
        items = db.execute(
            "SELECT id, album_id, path, format, disc, track, disctotal, tracktotal"
            " FROM items ORDER BY disc, track, id"
        ).fetchall()
        return items, db.execute(ALBUMS).fetchall()


def walk(root):
    """All files that are not hidden, by folder, and how many folders failed."""
    failed = []
    found = {}
    for folder, below, names in os.walk(root, onerror=failed.append):
        below[:] = [name for name in below if not name.startswith(".")]
        found[folder] = [name for name in names if not name.startswith(".")]
    return found, len(failed)


def edition_of(row):
    """The MusicBrainz release group. Discogs leaves a zero there."""
    try:
        return str(UUID(row["mb_releasegroupid"] or ""))
    except ValueError:
        return None


def release_of(row):
    """The release and its provider, or None when either is not known."""
    source = provider(row)
    return (source, row["mb_albumid"]) if source and row["mb_albumid"] else None


def named(row):
    """Artist and title without case, accents, spaces and punctuation."""
    artist, title = letters(row["albumartist"]), letters(row["album"])
    return (artist, title) if artist and title else None


def duplicates(albums):
    """Albums that may be the same one, in groups. Copies of one release are a
    group of their own, also when it has other editions in the library."""
    alike = defaultdict(list)
    for row in albums:
        if release := release_of(row):
            alike["release", release].append(row)
        if edition := edition_of(row):
            alike["edition", edition].append(row)
        if name := named(row):
            alike["name", name].append(row)
    groups = {row["id"]: {row["id"]} for row in albums}
    result = []
    for (reason, _), found in alike.items():
        # One name can be two albums, when MusicBrainz tells them apart.
        if len(found) < 2 or reason == "name" and all(map(edition_of, found)):
            continue
        if reason == "release":
            result.append((reason, found))
        joined = set().union(*(groups[row["id"]] for row in found))
        for key in joined:
            groups[key] = joined
    rows = {row["id"]: row for row in albums}
    for group in {min(group): group for group in groups.values()}.values():
        found = [rows[key] for key in group]
        if len({release_of(row) or row["id"] for row in found}) > 1:
            # Only what holds for all of them
            alone = len({*map(named, found)}) == 1 and not all(map(edition_of, found))
            result.append(("name" if alone else "edition", found))
    order = ("release", "name", "edition")
    result = [(why, sorted(g, key=lambda r: r["added"] or 0)) for why, g in result]
    result.sort(key=lambda g: (order.index(g[0]), named(g[1][0]) or ("", "")))
    return result


def switchable(albums):
    """Albums from Discogs whose release MusicBrainz has too, by its own links.
    None when MusicBrainz did not answer."""
    numbered = [
        row
        for row in albums
        if provider(row) == "Discogs" and (row["mb_albumid"] or "").isdecimal()
    ]
    if not numbered or not get_metadata_source("MusicBrainz"):
        return []
    try:
        found = linked(sorted({row["mb_albumid"] for row in numbered}))
    except Exception as error:  # noqa: BLE001 - the rest of the result still counts
        log.warning(f"Could not ask MusicBrainz ({type(error).__name__})")
        return None
    return [row for row in numbered if row["mb_albumid"] in found]


def absent_files(lib, items, files):
    """Tracks whose file is gone, also by the time all others were checked."""

    def gone(item):
        path = located(lib, item["path"])
        return path.name not in files.get(str(path.parent), ()) and not path.is_file()

    first = [item for item in items if gone(item)]
    if not first:
        return []
    if len(first) == len(items):
        raise Unavailable  # The disk rather than every album
    current = {item["id"]: item["path"] for item in rows(lib)[0]}
    # An import or a deletion can have moved it on since.
    return [i for i in first if current.get(i["id"]) == i["path"] and gone(i)]


def strays(lib, files, used, age):
    """Files the library does not use. Those beside an album are only counted,
    apart from audio, as covers and logs belong there."""
    root = Path(os.fsdecode(lib.directory))
    real = {folder: os.path.realpath(folder) for folder in files}
    homes = {folder for folder, _ in used}
    above = {str(p) for home in homes for p in Path(home).parents}
    top = os.path.realpath(root)
    folders, beside = [], 0
    for folder, names in files.items():
        inside = [real[folder], *map(str, Path(real[folder]).parents)]
        near = real[folder] in above or any(
            path in homes for path in inside if path != top
        )
        stray = []
        for name in names:
            path = Path(folder, name)
            if (real[folder], name) in used:
                continue
            if near and path.suffix.lower() not in AUDIO:
                beside += 1
                continue
            try:
                stat = path.lstat()
            except OSError:
                continue  # Moved since
            if time.time() - max(stat.st_mtime, stat.st_ctime) >= age:
                stray.append(path)
        if stray:
            folders.append(
                {
                    "folder": shown(os.path.relpath(folder, root)),
                    "audio": sum(path.suffix.lower() in AUDIO for path in stray),
                    "files": len(stray),
                    "size": sum(size(path) or 0 for path in stray),
                    "names": [shown(path.name) for path in sorted(stray)[:5]],
                }
            )
    folders.sort(key=lambda entry: (not entry["audio"], entry["folder"].lower()))
    return folders, beside


def scan(lib, age):
    began = time.monotonic()
    root = os.fsdecode(lib.directory)
    if not os.path.isdir(root):
        raise Unavailable
    files, unreadable = walk(root)
    items, albums = rows(lib)
    names = {folder: set(found) for folder, found in files.items()}
    gone = absent_files(lib, items, names)
    # Read again, so that an import that ended meanwhile is not called a stray.
    again, covers = rows(lib)
    paths = [row["path"] for row in [*items, *again]]
    paths += [row["artpath"] for row in [*albums, *covers] if row["artpath"]]
    real = {}
    used = set()
    for path in {*paths}:
        path = located(lib, path)
        folder = str(path.parent)
        if folder not in real:
            real[folder] = os.path.realpath(folder)
        used.add((real[folder], path.name))
    folders, beside = strays(lib, files, used, age)

    tracks = defaultdict(list)
    for item in items:
        tracks[item["album_id"]].append(item)
    lost = defaultdict(list)
    for item in gone:
        lost[item["album_id"]].append(shown(located(lib, item["path"]).name))
    remaining = {row["id"] for row in covers}
    albums = [row for row in albums if tracks[row["id"]] and row["id"] in remaining]

    def describe(row):
        own = tracks[row["id"]]
        return summary(row, len(own), ",".join({item["format"] or "" for item in own}))

    found, unknown = [], 0
    for row in albums:
        own = tracks[row["id"]]
        missing = lacking(own)
        unknown += missing is None
        art = "none"
        if row["artpath"]:
            art = None if located(lib, row["artpath"]).is_file() else "gone"
        if missing or art or lost[row["id"]]:
            found.append(
                {
                    **describe(row),
                    "missing": missing or None,
                    "gone": lost[row["id"]],
                    "art": art,
                }
            )

    def order(album):
        return album["artist"].lower(), album["year"] or 0, album["title"].lower()

    found.sort(key=order)
    better = switchable(albums)
    return {
        "at": now(),
        "seconds": round(time.monotonic() - began, 1),
        "albums": len(remaining),
        "tracks": len(items),
        "findings": found,
        "duplicates": [
            {
                "reason": reason,
                "albums": [
                    {**describe(row), "edition": row["albumdisambig"] or None}
                    for row in group
                ],
            }
            for reason, group in duplicates(albums)
        ],
        "switchable": better and sorted(map(describe, better), key=order),
        "loose": lost[None],  # Missing files of tracks without an album
        "unknown": unknown,  # Albums without a track total
        "folders": folders[:LISTED],
        "more": max(len(folders) - LISTED, 0),
        "beside": beside,
        "unreadable": unreadable,
    }
