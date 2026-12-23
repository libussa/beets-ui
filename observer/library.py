"""Read-only views of the library for the UI. The worker serves them.

A read-only connection means that no request here can change the database.
"""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from beets import config
from beetsplug.inbox import picture
from unidecode import unidecode

ORDERS = {
    "added": "added DESC, id DESC",
    "artist": "unidecode(albumartist) COLLATE NOCASE, year, album, id",
    "year": "year DESC, unidecode(albumartist) COLLATE NOCASE, album, id",
}
PAGE = 200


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
            f"SELECT * FROM albums WHERE {where} ORDER BY {ORDERS[sort]}"
            " LIMIT ? OFFSET ?",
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


def revision(album, items, files):
    """Changes with the album, its tracks or their files, or if the ID is reused."""
    facts = [album["id"], album["added"], os.fsdecode(album["artpath"] or b"")]
    for item, file in zip(items, files, strict=True):
        try:
            stat = file.stat()
            facts += [item["id"], str(file), stat.st_size, stat.st_mtime_ns]
        except OSError:
            facts += [item["id"], str(file), None]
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
        album = db.execute("SELECT * FROM albums WHERE id = ?", [key]).fetchone()
        items = db.execute(
            "SELECT * FROM items WHERE album_id = ? ORDER BY disc, track, id", [key]
        ).fetchall()
    if not album or not items:
        return None
    files = [located(lib, item["path"]) for item in items]
    tracks = [
        track(item, file, file.name) for item, file in zip(items, files, strict=True)
    ]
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
        # What a request to delete the album must repeat.
        "revision": revision(album, items, files),
        # Beets then skips folders it imported before, even without this album.
        "incremental": config["import"]["incremental"].get(bool),
    }


def artwork(lib, key):
    with connect(lib) as db:
        row = db.execute("SELECT artpath FROM albums WHERE id = ?", [key]).fetchone()
    return picture(located(lib, row["artpath"])) if row and row["artpath"] else None
