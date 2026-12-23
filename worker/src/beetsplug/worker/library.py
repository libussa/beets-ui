"""Read-only views of the library for the UI. The worker serves them.

A read-only connection means that no request here can change the database.
"""

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from beets import config
from beets.util import fnmatch_all
from beetsplug.inbox import picture
from unidecode import unidecode

ORDERS = {
    "added": "added DESC, id DESC",
    "artist": "unidecode(albumartist) COLLATE NOCASE, year, album, id",
    "year": "year DESC, unidecode(albumartist) COLLATE NOCASE, album, id",
}
PAGE = 200
# Clutter by default in Beets. These go without a mention.
JUNK = ["Thumbs.DB", ".DS_Store"]
# Beets keeps the provider of a release on its tracks, and mostly on the album.
ALBUMS = """SELECT *, coalesce(
    (SELECT value FROM album_attributes
     WHERE entity_id = albums.id AND key = 'data_source'),
    (SELECT value FROM items JOIN item_attributes ON entity_id = items.id
     WHERE album_id = albums.id AND key = 'data_source' LIMIT 1)
) AS data_source FROM albums"""


def get(lib, path, params):
    """The answer to one request, a picture, or None when it does not exist."""
    match path.strip("/").split("/"):
        case ["albums"]:
            return browse(lib, **params)
        case ["albums", key] if not params:
            return details(lib, int(key))
        case ["albums", key, "art"] if not params:
            return artwork(lib, int(key))
    return None


def connect(lib):
    uri = Path(os.fsdecode(lib.path)).absolute().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.create_function("unidecode", 1, plain, deterministic=True)
    return closing(db)


def plain(text):
    # Most text needs no conversion, which is the slow part of a search.
    return text if text and text.isascii() else unidecode(text or "")


def letters(text):
    """Text to compare, without case, accents, spaces and punctuation."""
    return re.sub(r"[\W_]", "", plain(text).lower())


def spans(numbers):
    """[1, 2, 3, 5] as 1–3, 5"""
    runs = []
    for number in sorted(numbers):
        if runs and runs[-1][1] == number - 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in runs)


def lacking(items):
    """What the track totals say is not there, or None when there are no totals."""
    per_disc = config["per_disc_numbering"].get(bool)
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
        numbers = Counter(item["track"] for item in tracks)
        absent = {*range(1, total + 1)} - {*numbers}
        prefix = f"disc {disc} " if disc and len(discs) > 1 else ""
        if short <= 0:
            # A second copy of one track can hide that another is not there.
            twice = [n for n, times in numbers.items() if n and times > 1]
            if absent and twice and all(numbers):
                count += len(absent)
                notes.append(
                    f"{prefix}track {spans(absent)} (not certain, as track"
                    f" {spans(twice)} is there more than once)"
                )
            continue
        count += short
        # Without proper numbers, only the count is known.
        known = len(absent) == short
        what = f"track {spans(absent)}" if known else f"{short} of {total} tracks"
        notes.append(prefix + what)
    if per_disc:
        last = max(item["disctotal"] or 0 for item in items)
        if absent := {*range(1, last + 1)} - {*discs}:
            notes.append(f"all of disc {spans(absent)}")
    return {"count": count, "notes": notes} if notes else {}


def browse(lib, q="", format="", sort="added", offset=0, limit=60):
    """Albums where each word is in the artist, title, year or one track."""
    where, values = ["EXISTS (SELECT 1 FROM items WHERE album_id = albums.id)"], []
    for word in unidecode(q).split():
        for special in "\\%_":
            word = word.replace(special, "\\" + special)
        where.append(
            "(unidecode(albumartist || ' ' || album) || ' ' || year LIKE ? ESCAPE '\\'"
            " OR id IN (SELECT album_id FROM items"
            " WHERE unidecode(artist || ' ' || title) LIKE ? ESCAPE '\\'))"
        )
        values += [f"%{word}%"] * 2
    if format:
        where.append("id IN (SELECT album_id FROM items WHERE format = ?)")
        values.append(format)
    if sort not in ORDERS:
        raise ValueError
    where = " AND ".join(where)
    page = [min(max(int(limit), 1), PAGE), max(int(offset), 0)]
    with connect(lib) as db:
        db.execute("BEGIN")  # The count and the page must agree.
        [total] = db.execute(f"SELECT count(*) FROM albums WHERE {where}", values)
        rows = db.execute(
            f"{ALBUMS} WHERE {where} ORDER BY {ORDERS[sort]} LIMIT ? OFFSET ?",
            [*values, *page],
        ).fetchall()
        formats = db.execute(
            "SELECT DISTINCT format FROM items WHERE album_id AND format != ''"
            " ORDER BY format"
        )
        return {
            "albums": [
                summary(
                    row,
                    *db.execute(
                        "SELECT count(*), group_concat(DISTINCT format) FROM items"
                        " WHERE album_id = ?",
                        [row["id"]],
                    ).fetchone(),
                )
                for row in rows
            ],
            "total": total[0],
            "formats": [name for [name] in formats],
        }


def provider(row):
    """Whose release ID an album has, or None when that is not known. Two
    providers can use the same ID, but only MusicBrainz has UUIDs."""
    try:
        return row["data_source"] or (UUID(row["mb_albumid"] or "") and "MusicBrainz")
    except ValueError:
        return None


def summary(row, tracks, formats):
    added = row["added"] and datetime.fromtimestamp(row["added"], UTC).isoformat()
    art = f"/api/library/{row['id']}/art" if row["artpath"] else None
    return {
        "id": row["id"],
        "artist": row["albumartist"] or "",
        "title": row["album"] or "",
        "year": row["year"] or None,
        "added": added or None,
        "tracks": tracks,
        "format": ", ".join(sorted((formats or "").split(","))) or None,
        "release_id": row["mb_albumid"] or None,
        "provider": provider(row),
        "artwork": art,
    }


def located(lib, path):
    """Beets stores paths inside the music directory relative to it."""
    return Path(os.fsdecode(lib.directory), os.fsdecode(path))


def shown(path):
    """A path as text. Old file names are not always valid UTF-8."""
    return os.fsencode(path).decode("utf-8", "replace")


def size(path):
    try:
        return path.stat().st_size
    except OSError:
        return None


def others(lib, key):
    """Every file the library uses for anything but this album."""
    with connect(lib) as db:
        rows = [
            *db.execute("SELECT path FROM items WHERE album_id IS NOT ?", [key]),
            *db.execute("SELECT artpath FROM albums WHERE id != ?", [key]),
        ]
    return [path for [path] in rows if path]


def clutter(lib, key, files, art):
    """The files that Beets would delete along with the folders of an album, going
    by its setting for clutter. If one belongs to another album, all of them stay."""
    patterns = [os.fsencode(name) for name in config["clutter"].as_str_seq()]
    root = Path(os.path.normpath(os.fsdecode(lib.directory)))
    files = [Path(os.path.normpath(file)) for file in files]
    gone, found = {*files, *art}, []
    for folder in {file.parent for file in files}:
        for parent in [folder, *folder.parents]:
            if parent in gone:
                continue
            if parent.is_symlink() or root not in parent.parents:
                break
            try:
                rest = [path for path in parent.iterdir() if path not in gone]
            except OSError:
                break
            if not fnmatch_all([os.fsencode(path.name) for path in rest], patterns):
                break
            for path in rest:
                inside = [path]
                if path.is_dir() and not path.is_symlink():
                    inside = [
                        p for p in path.rglob("*") if p.is_symlink() or p.is_file()
                    ]
                found += inside
            gone.add(parent)
    found = [path for path in found if path.name not in JUNK]
    if found:
        names = {path.name for path in found}
        used = [located(lib, path) for path in others(lib, key)]
        used = {os.path.realpath(path) for path in used if path.name in names}
        if any(os.path.realpath(path) in used for path in found):
            return []
    return sorted(found)


def revision(album, items, files, extra):
    """Changes with the album, its tracks, their files or the clutter beside them,
    or if the ID is reused."""
    facts = [album["id"], album["added"], os.fsdecode(album["artpath"] or b"")]
    for item, file in zip(items, files, strict=True):
        try:
            stat = file.stat()
            facts += [item["id"], str(file), stat.st_size, stat.st_mtime_ns]
        except OSError:
            facts += [item["id"], str(file), None]
    for path in extra:
        try:
            stat = path.lstat()  # A link goes, not what it leads to.
            facts += [str(path), stat.st_size, stat.st_mtime_ns]
        except OSError:
            facts += [str(path), None]
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


def track(item, path, name):
    """One track in the library, or in a download it can be compared with."""
    fields = ("disc", "track", "title", "artist", "length", "format")
    fields += ("bitrate", "samplerate", "bitdepth")
    return {
        "file": shown(name),
        "size": size(path),  # None when the file is missing
        **{field: item[field] or None for field in fields},
    }


def details(lib, key):
    with connect(lib) as db:
        db.execute("BEGIN")
        album = db.execute(f"{ALBUMS} WHERE id = ?", [key]).fetchone()
        items = db.execute(
            "SELECT * FROM items WHERE album_id = ? ORDER BY disc, track, id", [key]
        ).fetchall()
    if not album or not items:
        return None
    files = [located(lib, item["path"]) for item in items]
    tracks = [
        track(item, file, file.name) for item, file in zip(items, files, strict=True)
    ]
    art = [located(lib, album["artpath"])] if album["artpath"] else []
    extra = clutter(lib, key, files, art)
    parent = os.path.commonpath([file.parent for file in files])
    return {
        **summary(album, len(items), ",".join({i["format"] or "" for i in items})),
        "label": album["label"] or None,
        "catalog": album["catalognum"] or None,
        "country": album["country"] or None,
        "media": ", ".join(sorted({i["media"] for i in items if i["media"]})) or None,
        "edition": album["albumdisambig"] or None,
        "discogs_id": album["discogs_albumid"] or None,
        "folders": sorted({shown(file.parent) for file in files}),
        "size": sum(track["size"] or 0 for track in tracks),
        "items": tracks,
        "missing": lacking(items) or None,
        "covered": any(path.is_file() for path in art),
        # Deleting the album deletes these too.
        "clutter": [shown(os.path.relpath(path, parent)) for path in extra],
        # What a request to delete the album must repeat.
        "revision": revision(album, items, files, extra),
        # Beets then skips folders it imported before, even without this album.
        "incremental": config["import"]["incremental"].get(bool),
    }


def artwork(lib, key):
    with connect(lib) as db:
        row = db.execute("SELECT artpath FROM albums WHERE id = ?", [key]).fetchone()
    return picture(located(lib, row["artpath"])) if row and row["artpath"] else None
