"""Look over the whole library for what is missing, or in it by accident.

Only reads. The result is a finding to look at, and nothing here repairs it.
"""

import json
import os
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from threading import Lock, Thread
from uuid import UUID

from beets import config, logging
from beetsplug.inbox import AUDIO, FEED, now, publish
from beetsplug.library import connect, located, plain, shown, size, summary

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
        return items, db.execute("SELECT * FROM albums").fetchall()


def walk(root):
    """All files that are not hidden, by folder, and how many folders failed."""
    failed = []
    found = {}
    for folder, below, names in os.walk(root, onerror=failed.append):
        below[:] = [name for name in below if not name.startswith(".")]
        found[folder] = [name for name in names if not name.startswith(".")]
    return found, len(failed)


def spans(numbers):
    """[1, 2, 3, 5] as 1–3, 5"""
    runs = []
    for number in sorted(numbers):
        if runs and runs[-1][1] == number - 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in runs)


def lacking(items, per_disc):
    """What the track totals say is not there, or None when there are no totals."""
    discs = defaultdict(list)
    for item in items:
        discs[item["disc"] or 1].append(item)
    if not any(item["tracktotal"] for item in items):
        return None
    if len(discs) > 1:
        # The setting may have changed since, or the files kept their own numbers.
        # Discs that use the same number count from one.
        numbers = Counter(n for d in discs.values() for n in {i["track"] for i in d})
        per_disc = max(numbers.values()) > 1
    groups = discs if per_disc else {None: items}
    count, notes = 0, []
    for disc, tracks in sorted(groups.items(), key=lambda group: group[0] or 0):
        total = max(item["tracktotal"] or 0 for item in tracks)
        short = total - len(tracks)
        if short <= 0:
            continue
        count += short
        absent = {*range(1, total + 1)} - {item["track"] for item in tracks}
        prefix = f"disc {disc} " if disc and len(discs) > 1 else ""
        # Without proper numbers, only the count is known.
        known = len(absent) == short
        what = f"track {spans(absent)}" if known else f"{short} of {total} tracks"
        notes.append(prefix + what)
    if per_disc:
        last = max(item["disctotal"] or 0 for item in items)
        if absent := {*range(1, last + 1)} - {*discs}:
            notes.append(f"all of disc {spans(absent)}")
    return {"count": count, "notes": notes} if notes else {}


def edition_of(row):
    """The MusicBrainz release group. Discogs leaves a zero there."""
    try:
        return str(UUID(row["mb_releasegroupid"] or ""))
    except ValueError:
        return None


def named(row):
    """Artist and title without case, accents, spaces and punctuation."""
    artist, title = (
        re.sub(r"[\W_]", "", plain(row[field]).lower())
        for field in ("albumartist", "album")
    )
    return (artist, title) if artist and title else None


def duplicates(albums):
    """Albums that may be the same one, in groups, with the strongest reason."""
    alike = defaultdict(list)
    for row in albums:
        if row["mb_albumid"]:
            alike["release", row["mb_albumid"]].append(row)
        if edition := edition_of(row):
            alike["edition", edition].append(row)
        if name := named(row):
            alike["name", name].append(row)
    groups = {row["id"]: {row["id"]} for row in albums}
    reasons = defaultdict(set)
    for (reason, _), found in alike.items():
        # One name can be two albums, when MusicBrainz tells them apart.
        if reason == "name" and all(map(edition_of, found)):
            continue
        if len(found) > 1:
            joined = set().union(*(groups[row["id"]] for row in found))
            for key in joined:
                groups[key] = joined
                reasons[key].add(reason)
    rows = {row["id"]: row for row in albums}
    order = ("release", "name", "edition")
    result = []
    for group in {min(group): group for group in groups.values()}.values():
        if len(group) > 1:
            reason = min(set().union(*(reasons[key] for key in group)), key=order.index)
            found = sorted((rows[key] for key in group), key=lambda r: r["added"] or 0)
            result.append((reason, found))
    result.sort(key=lambda g: (order.index(g[0]), named(g[1][0]) or ("", "")))
    return result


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
    per_disc = config["per_disc_numbering"].get(bool)
    remaining = {row["id"] for row in covers}
    albums = [row for row in albums if tracks[row["id"]] and row["id"] in remaining]

    def describe(row):
        own = tracks[row["id"]]
        return summary(row, len(own), ",".join({item["format"] or "" for item in own}))

    found, unknown = [], 0
    for row in albums:
        own = tracks[row["id"]]
        missing = lacking(own, per_disc)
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
    found.sort(key=lambda a: (a["artist"].lower(), a["year"] or 0, a["title"].lower()))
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
        "loose": lost[None],  # Missing files of tracks without an album
        "unknown": unknown,  # Albums without a track total
        "folders": folders[:LISTED],
        "more": max(len(folders) - LISTED, 0),
        "beside": beside,
        "unreadable": unreadable,
    }
