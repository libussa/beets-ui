"""Import attempts, as the feed keeps them, and the albums they brought in."""

import json
import os
import re
from datetime import datetime
from pathlib import Path

from beets import logging
from beets.dbcore.query import PathQuery
from beets.library import Item, ReadError
from beetsplug.inbox import AUDIO, FEED, base
from beetsplug.worker import library

log = logging.getLogger("beets")
STAMP = "beets_ui_attempt"  # Item attribute, never written to files
SETTLED = ("needs_review", "duplicate", "failed", "imported")


class Refused(Exception):
    """A request that no longer holds. The text is the reason for the UI."""


def read(key):
    return json.loads((FEED / f"{key}.json").read_bytes())


def attempts():
    jobs = []
    for path in FEED.glob("*.json"):
        if re.fullmatch("[0-9a-f]{32}", path.stem):
            try:
                jobs.append(read(path.stem))
            except ValueError:
                log.warning(f"Ignoring unreadable report {path.name}")
    return sorted(jobs, key=lambda job: (job["history"][-1]["at"], job["id"]))


def folders(job):
    """The folders of the album. One that was never read has no list."""
    return job.get("folders") or [job["source"]]


def covers(job):
    """Every folder an attempt read, including those inside an album folder."""
    return {*job.get("covers", []), *folders(job)}


def latest(jobs):
    """The newest attempt that covers each folder. One can cover several discs."""
    return {folder: job for job in jobs for folder in covers(job)}


def added(lib, job):
    """The album an attempt brought in, by the worker or by Beets on its own."""
    if album := stamped(lib, job["id"]):
        return album
    album = job.get("album_id") and lib.get_album(job["album_id"])
    # The ID of a removed album can be used again, by one added later.
    ended = datetime.fromisoformat(job["history"][-1]["at"]).timestamp()
    # One that was switched to MusicBrainz still names its Discogs release.
    ids = album and (album.mb_albumid or None, str(album.discogs_albumid))
    same = album and job["release_id"] in ids and album.added <= ended
    return album if same else None


def recovering(lib, job):
    """The album in the library whose missing tracks this download may have."""
    wanted = job.get("recovers")
    album = wanted and lib.get_album(wanted["album"])
    return album if album and album.added == wanted["added"] else None


def stamped(lib, key):
    """The album an attempt added. Its tracks carry the stamp from the start."""
    item = lib.items(f"{STAMP}:{key}").get()
    return item and item.get_album()


def files(key):
    """The audio files of a download, as they are now. Reads only their headers."""
    job = next((job for job in [*attempts(), *skips()] if job["id"] == key), None)
    if not job:
        return None
    parent = base([Path(folder) for folder in folders(job)])
    tracks, unread = [], []
    for folder in map(Path, covers(job)):
        for path in folder.iterdir() if folder.is_dir() else ():
            hidden = path.name.startswith(".") or path.is_symlink()
            if hidden or path.suffix.lower() not in AUDIO or not path.is_file():
                continue
            name = os.path.relpath(path, parent)
            try:
                item = Item.from_path(os.fsencode(path))
            except ReadError:
                unread.append(library.shown(name))  # Beets leaves these out.
                continue
            tracks.append(library.track(item, path, name))
    tracks.sort(key=lambda t: (t["disc"] or 0, t["track"] or 0, t["file"]))
    size = sum(track["size"] or 0 for track in tracks)
    return {"items": tracks, "size": size, "unread": sorted(unread)}


def replaced(job):
    """The album that an attempt was asked to replace, as the user saw it."""
    existing = job.get("request", {}).get("existing")
    return existing if isinstance(existing, dict) else None


def sourced(lib, job):
    """Tracks in the library whose files are still in the download."""
    return [
        item
        for folder in folders(job)
        for item in lib.items(PathQuery("path", os.fsencode(folder)))
    ]


def reviewed(job, release, provider):
    """The candidate for one release. Two providers can use the same ID. Older
    requests name none, as they were all for MusicBrainz."""
    asked = release, provider or "MusicBrainz"
    for match in job.get("candidates", []):
        if (match["release_id"], match.get("provider")) == asked:
            return match
    return None


def shown(match):
    """What the user agreed to. Scores depend on configuration, not on this."""

    def tracks(kind):
        return sorted(
            (
                {key: value for key, value in track.items() if key != "penalties"}
                for track in match[kind]
            ),
            key=lambda track: (track.get("index") or 0, track.get("file") or ""),
        )

    lists = {kind: tracks(kind) for kind in ("mapping", "missing", "extra")}
    return {**match, **lists, "distance": None, "penalties": None}


def skips():
    """Historical skips from the last snapshot. They never ran under the observer."""
    try:
        return read("library")["skips"]
    except (OSError, ValueError):
        return []


def lookup_failed(job):
    """A failed import the user confirmed does not count. It keeps its review."""
    reason = job["history"][-1]["reason"]
    operation = job.get("request", {}).get("operation", "retry")
    return (
        # A restart must not end the automatic retries early.
        (
            reason == "provider_failure"
            or reason == "interrupted"
            and (job.get("retries") or operation == "watch")
        )
        and operation in ("retry", "watch")
    )


def unattended(job, jobs):
    """Whether nothing but failed lookups came before a decision on this album.
    Once the user has had a review of it, or asked for a release, they decide."""
    return not job.get("recovers") and all(
        lookup_failed(other)
        and not other.get("request", {}).get("release")
        # A report of the watcher, rather than of an import someone attended
        and ("request" in other or other.get("decision") == "automatic")
        for other in jobs
        if covers(other) & covers(job)
    )
