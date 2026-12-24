"""Delete one album from the library and its files, once confirmed in the UI.

Only Beets removes anything. Every file must be inside the music directory and
belong to this album alone, so a download it was imported from stays.
"""

import os
from functools import cache
from pathlib import Path
from uuid import uuid4

from beets import config
from beets.dbcore.query import PathQuery
from beetsplug.inbox import FEED, emit
from beetsplug.worker.jobs import Refused, read
from beetsplug.worker.library import JUNK, clutter, details, located, others, shown

PREFIX = "delete-"
SETTLED = ("deleted", "failed")
LISTED = 50  # Leftover files named in a report


def reports():
    for path in FEED.glob(PREFIX + "*.json"):
        try:
            yield read(path.stem)
        except ValueError:
            continue


def unfinished():
    return [r["id"] for r in reports() if r["history"][-1]["status"] not in SETTLED]


def prepare(lib, album, revision, replaced_by=None):
    """Report a new request, or return the one already made for this album. It can
    name the album that replaces it, which must then still be complete."""
    for report in reports():
        same = (report["album_id"], report["revision"]) == (album, revision)
        if same and report["history"][-1]["status"] != "failed":
            return report["id"], False
    found = details(lib, album)
    if not found:
        raise Refused("unknown_album")
    if found["revision"] != revision:
        raise Refused("album_changed")
    new = replaced_by and details(lib, replaced_by)
    if replaced_by and not new:
        raise Refused("replacement_missing")
    kept = ("artist", "title", "year", "format", "tracks", "size", "folders")
    kept += ("clutter",)
    report = {
        "id": PREFIX + uuid4().hex,
        "album_id": album,
        "revision": revision,
        **{name: found[name] for name in kept},
        "replaced_by": new and {"album": replaced_by, "revision": new["revision"]},
        "left": [],
        "history": [],
    }
    emit(report, "queued")
    return report["id"], True


def paths(lib, album):
    files = [located(lib, item.path) for item in album.items()]
    return files, [located(lib, album.artpath)] if album.artpath else []


def obstacle(lib, key, revision, sources):
    """Why this album cannot be deleted as it was shown, or None."""
    found = details(lib, key)
    if not found or found["revision"] != revision:
        return "album_changed"
    return objection(lib, lib.get_album(key), sources)


def objection(lib, album, sources):
    """Why these files must not be deleted, or None."""
    root = Path(os.fsdecode(lib.directory)).resolve()
    files, art = paths(lib, album)
    downloads = [Path(source).resolve() for source in sources]

    def downloaded(path):
        return any(path.is_relative_to(folder) for folder in downloads)

    for path in files + art:
        real = path.resolve()
        if real == root or not real.is_relative_to(root):
            return "outside_library"
        if downloaded(real):
            return "source_in_library"
        if path.exists() and not os.access(path.parent, os.W_OK | os.X_OK):
            return "not_writable"
    # These go with the folder. Of a link, only the link itself goes.
    extra = clutter(lib, album.id, files, art)
    if any(downloaded(path.parent.resolve() / path.name) for path in extra):
        return "source_in_library"
    resolve = cache(os.path.realpath)

    def place(path):
        # Two folders can be the same one, through a link.
        return resolve(path.parent), path.name

    mine = {place(path) for path in files + art}
    if any(place(located(lib, path)) in mine for path in others(lib, album.id)):
        return "shared_files"
    return None


def complete(lib, album, revision):
    """Whether this is still the album that was checked. An ID can be reused."""
    found = details(lib, album)
    return (
        bool(found)
        and found["revision"] == revision
        and all(track["size"] for track in found["items"])
    )


def run(lib, key, sources):
    """Delete one album. Runs in its own process, holding the lock."""
    report = read(key)
    if (new := report.get("replaced_by")) and not complete(lib, **new):
        emit(report, "failed", "replacement_missing")
        return
    seen = report["album_id"], report["revision"]
    if reason := obstacle(lib, *seen, sources):
        emit(report, "failed", reason)
        return
    album = lib.get_album(report["album_id"])
    files, art = paths(lib, album)
    # What to look for afterwards, even if this process does not survive. In hex,
    # as a name that is not valid UTF-8 would make the report unreadable.
    present = [os.fsencode(path).hex() for path in files + art if path.exists()]
    emit(report, "deleting", files=present, added=album.added)
    # Beets deletes what counts as clutter along with the folder. The revision
    # that was just checked covers the files that were named.
    if not details(lib, album.id)["clutter"]:
        config["clutter"] = JUNK
    with lib.transaction():
        try:
            # Not once the files are gone, when it could still be refused.
            lib._connection().execute("BEGIN EXCLUSIVE")
            album.remove(delete=True)
        except Exception:
            # Beets would commit half of it. Keep the album, to delete it again.
            lib._connection().rollback()
            raise


def settle(lib, key):
    """Decide what happened from the library and the disk, not from the process."""
    report = read(key)
    status = report["history"][-1]["status"]
    if status in SETTLED:
        return
    if status == "queued":
        emit(report, "failed", "interrupted")
        return
    files = [os.fsdecode(bytes.fromhex(name)) for name in report.pop("files")]
    left = [path for path in files if os.path.lexists(path)]
    album = lib.get_album(report["album_id"])
    # Another album can take the ID before a restarted worker gets here.
    if album and album.added == report["added"]:
        if len(left) == len(files):
            emit(report, "failed", "nothing_deleted")
        else:
            emit(report, "failed", "partial_delete", left=named(left))
    elif left:
        emit(report, "failed", "files_left", left=named(left))
    else:
        folders = sorted({os.path.dirname(path) for path in files})
        emit(report, "deleted", left=named(leftovers(lib, folders)))


def named(files):
    return [shown(path) for path in files[:LISTED]]


def leftovers(lib, folders):
    """Files such as logs that Beets does not track, unless others live there."""
    left = []
    for folder in folders:
        if not lib.items(PathQuery("path", os.fsencode(folder))).get():
            for parent, _, names in os.walk(folder):
                left += [os.path.join(parent, name) for name in sorted(names)]
                if len(left) >= LISTED:
                    return left
    return left
