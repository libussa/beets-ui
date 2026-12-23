"""Passive album reporting for Beets 2.15.0. No imports initiated here."""

import argparse
import hashlib
import json
import logging
import os
import re
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from uuid import UUID, uuid4

import yaml
from beets import plugins, ui
from beets.importer import Action, DuplicateAction, ImportTask
from beets.importer.tasks import MULTIDISC_PATTERNS
from beets.library import Item
from beets.util import get_most_common_tags

FEED = Path(os.getenv("BEETS_UI_FEED", "/config/inbox"))
AUDIO = (".aac", ".aif", ".aiff", ".ape", ".dsf", ".flac", ".m4a", ".mp3")
AUDIO += (".mpc", ".ogg", ".opus", ".wav", ".wma", ".wv")
# Only these origin.yaml fields leave the host. The file can hold private links.
ORIGIN = {
    "artist": ("Artist", "Main artists"),
    "title": ("Name",),
    "year": ("Edition year", "Original year"),
    "label": ("Record label", "Original release label"),
    "catalog": ("Catalog number", "Original catalog number"),
    "media": ("Media",),
    "edition": ("Edition",),
}


def publish(name, data):
    path = FEED / name
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex)
    with temp.open("wb") as file:
        file.write(
            data
            if isinstance(data, bytes)
            else json.dumps(data, allow_nan=False).encode()
        )
        file.flush()
        os.fsync(file.fileno())  # The worker relies on these surviving a crash.
    temp.replace(path)


def picture(path):
    """The bytes and type of a small JPEG or PNG file, or None."""
    if (
        not path
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 8 * 1024**2
    ):
        return None
    data = path.read_bytes()
    if data.startswith(b"\xff\xd8\xff"):
        return data, "jpg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, "png"
    return None


def cover(path):
    if not (found := picture(path)):
        return None
    data, kind = found
    name = f"{hashlib.sha256(data).hexdigest()}.{kind}"
    publish("art/" + name, data)
    return "/api/art/" + name


def metadata(tags, items):
    return {
        "artist": tags.albumartist or items[0].artist,
        "title": tags.album,
        "year": tags.year or None,
        "format": ", ".join(sorted({item.format for item in items})),
        "tracks": len(items),
    }


def edition(info):
    """Album fields shared by file tags and provider releases."""
    return {
        "artist": info.artist or None,
        "title": info.album or None,
        "year": info.year or None,
        "country": info.country or None,
        "label": info.label or None,
        "catalog": info.catalognum or None,
        "media": info.media or None,
        "edition": info.albumdisambig or None,
    }


def stored(album):
    """The same fields of an album in the library, as an import left them."""
    media = sorted({item.media for item in album.items() if item.media})
    return {
        "artist": album.albumartist or None,
        "title": album.album or None,
        "year": album.year or None,
        "country": album.country or None,
        "label": album.label or None,
        "catalog": album.catalognum or None,
        "media": ", ".join(media) or None,
        "edition": album.albumdisambig or None,
    }


def written(items):
    """When the last audio file was written, usually the end of the download."""
    files = [item.filepath for item in items if item.filepath.is_file()]
    newest = max((path.stat().st_mtime for path in files), default=None)
    return newest and datetime.fromtimestamp(newest, UTC).isoformat()


def origin_tags(folder):
    try:
        # Keep scalars as written. Typed loading turns catalog number 0042 into 34
        # and raises on an impossible date in a field we never read.
        data = yaml.load((folder / "origin.yaml").read_bytes(), yaml.BaseLoader)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    tags = {
        field: next(
            (
                value
                for key in keys
                if isinstance(value := data.get(key), str)
                and value not in ("", "null", "~")
            ),
            None,
        )
        for field, keys in ORIGIN.items()
    }
    year = tags["year"] or ""
    tags["year"] = int(year) or None if year.isdecimal() else None
    return tags


def numbered(folder):
    """This folder and those beside it that look like discs of the same album. Beets
    joins folders whose names differ from a digit on. Years and sample rates would
    pass too, so the number must be short and different for each folder."""
    for pattern in MULTIDISC_PATTERNS:
        if (match := pattern.match(folder.name)) and folder.is_dir():
            disc = re.compile(re.escape(match[1]) + r"(\d{1,2})(?!\d)", re.IGNORECASE)
            found = {
                path: int(number[1])
                for path in folder.parent.iterdir()
                if (number := disc.match(path.name)) and path.is_dir()
            }
            if folder in found and len(set(found.values())) == len(found):
                return sorted(found, key=lambda path: path.name.lower())
            break
    return []


def discs(folder):
    """All folders of the album this one belongs to, or the folder alone. A disc
    can keep its audio one level down."""
    for disc in (folder, folder.parent):
        if len(found := numbered(disc)) > 1:
            return found
    return [folder]


def roots(paths):
    """The folders of a task, without those inside another."""
    return [
        path
        for path in paths
        if not any(path != other and path.is_relative_to(other) for other in paths)
    ]


def base(folders):
    """What reported file names are relative to. Discs can repeat file names."""
    return folders[0] if len(folders) == 1 else folders[0].parent


def fingerprint(folders, items):
    digest = hashlib.sha256()
    origins = [folder / "origin.yaml" for folder in folders]
    for path in sorted([item.filepath for item in items] + origins):
        if path.is_file():
            stat = path.stat()
            digest.update(
                os.fsencode(path.name)
                + f":{stat.st_size}:{stat.st_mtime_ns}\0".encode()
            )
    return digest.hexdigest()


def content(folders):
    """Hash everything an import would see. Unlike the fingerprint, this can
    authorize one. Links could point anywhere, so they never qualify."""
    digest = hashlib.sha256()
    for folder in folders:
        for path in [folder, *sorted(folder.rglob("*"))]:
            if path.is_symlink():
                return None
            if path.is_file():
                name = path.relative_to(base(folders))
                digest.update(os.fsencode(name) + b"\0")
                with path.open("rb") as stream:
                    digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def reviewable(job, task):
    """The content hash behind the reported evidence, if it can be accepted."""
    folders = [Path(folder) for folder in job["folders"]]
    if not job["whole"]:
        return None
    try:
        digest = content(folders)
        unchanged = fingerprint(folders, task.items) == job["fingerprint"]
    except OSError:
        return None
    return digest if unchanged else None


def source_data(folders, items):
    # The first disc wins, should several have a cover.
    names = {
        path.name.lower(): path
        for folder in reversed(folders)
        for path in folder.iterdir()
    }
    origin = next((f for f in folders if (f / "origin.yaml").is_file()), None)
    art = next(
        (
            names[name]
            for name in (
                "cover.jpg",
                "cover.png",
                "cover.jpeg",
                "folder.jpg",
                "front.jpg",
            )
            if name in names
        ),
        None,
    )
    return dict(
        **metadata(items[0], items),
        folders=[str(folder) for folder in folders],
        # Beets sees a single disc if given only that folder.
        whole=set(folders) == set(discs(folders[0])),
        fingerprint=fingerprint(folders, items),
        downloaded=written(items),
        origin=bool(origin),
        artwork=cover(art),
        tags=edition(get_most_common_tags(items)),
        origin_tags=origin and origin_tags(origin),
    )


def as_is(folders, items):
    """The album Beets stores when it keeps these tags. It takes the title from the
    first track and works out the artist from all of them."""
    task = ImportTask(None, None, [Item.from_path(item.path) for item in items])
    task.set_choice(Action.ASIS)
    task.align_album_level_fields()
    first = task.items[0]
    read = {item.filepath for item in items}
    return {
        "artist": first.albumartist,
        "title": first.album,
        "mixed": len({item.album for item in items}) > 1,
        # Beets leaves these out and only logs it.
        "unread": sum(
            path.suffix.lower() in AUDIO
            and not path.name.startswith(".")
            and path not in read
            for folder in folders
            for path in folder.iterdir()
        ),
    }


def release_id(info):
    # Discogs numbers its releases. Beets stores that as text.
    return str(info.album_id) if info.album_id else None


def candidate(match, folder):
    info = match.info
    url = info.data_url or ""
    return {
        **edition(info),
        "artist": info.artist or "",
        "title": info.album or "",
        "release_id": release_id(info),
        "provider": info.data_source,
        "url": url if url.startswith("https://") else None,
        "distance": float(match.distance),
        "tracks": len(info.tracks),
        "penalties": [
            {"name": name, "weight": weight} for name, weight in match.distance.items()
        ],
        "mapping": [
            {
                **source_track(item, folder),
                **release_track(track),
                "penalties": list(match.distance.tracks[track].keys()),
            }
            for item, track in match.mapping.items()
        ],
        "missing": [release_track(track) for track in match.extra_tracks],
        "extra": [source_track(item, folder) for item in match.extra_items],
    }


def source_track(item, folder):
    return {
        "file": str(item.filepath.relative_to(folder)),
        "title": item.title,
        "length": item.length,
    }


def release_track(track):
    return {
        "target": track.title,
        "target_length": track.length,
        "index": track.index,  # Across all discs
        "medium": track.medium,
        "medium_index": track.medium_index,
        "recording": track.track_id,
    }


def now():
    return datetime.now(UTC).isoformat()


def emit(job, status, reason=None, **fields):
    job.update(fields)
    job["history"].append({"status": status, "reason": reason, "at": now()})
    publish(job["id"] + ".json", job)


def passive(listener):
    # Beets normally propagates plugin exceptions into the import pipeline.
    @wraps(listener)
    def wrapped(self, *args, **kwargs):
        try:
            listener(self, *args, **kwargs)
        except Exception as error:  # noqa: BLE001 - never abort a Beets import
            self._log.warning(
                "Inbox report failed at {} ({})",
                listener.__name__,
                type(error).__name__,
            )

    return wrapped


class LookupErrors(logging.Handler):
    """Stock Beets 2.15 can log a metadata error and return zero candidates."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.active = {}

    def emit(self, record):
        # A log record has no task ID. Never attribute overlapping searches,
        # and never retain the log message or provider response.
        source = next(iter(getattr(record.msg, "args", ())), None)
        source = getattr(source, "data_source", source)
        # Another provider that fails takes nothing from what MusicBrainz said.
        ours = record.module == "metadata_plugins" and source == "MusicBrainz"
        if ours and len(self.active) == 1:
            task = next(iter(self.active), None)
            if task is not None:
                self.active[task] = True


class InboxPlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.pending = {}
        self.errors = LookupErrors()
        plugins.log.addHandler(self.errors)
        self.register_listener("import_task_start", self.start)
        self.register_listener("import_task_choice", self.choice)
        self.register_listener("album_imported", self.imported)
        self.register_listener("import", self.finished)

    @passive
    def start(self, session, task):
        if task.is_album and task.items:
            folder = Path(os.fsdecode(task.paths[0]))
            accepting = getattr(session, "job", None)
            if accepting and accepting["source"] != str(folder):
                return
            job = accepting or (watch_job() if os.getenv("BEETS_UI_ATTEMPT") else None)
            if (
                not job
                or job["source"] != str(folder)
                or job["history"][-1]["status"] not in ("waiting", "queued")
            ):
                job = {"id": uuid4().hex, "source": str(folder), "history": []}
            # Another plugin may already have replaced the tags on task.items.
            items = [Item.from_path(item.path) for item in task.items]
            paths = [Path(os.fsdecode(path)) for path in task.paths]
            job.update(source_data(roots(paths), items), as_is=as_is(paths, items))
            job["covers"] = [str(path) for path in paths]
            self.pending[task] = job
            self.errors.active[task] = False
            emit(job, "matching", None if job["origin"] else "missing_origin")

    @passive
    def choice(self, session, task):
        if task not in self.pending:
            return
        job = self.pending[task]
        provider_error = self.errors.active.pop(task, False)
        folder = base([Path(folder) for folder in job["folders"]])
        # Results of another provider must not hide that MusicBrainz is down.
        answered = any(
            match.info.data_source == "MusicBrainz" for match in task.candidates
        )
        silent = provider_error and not answered
        job.update(
            unanswered="MusicBrainz" if silent else None,
            candidates=[candidate(c, folder) for c in task.candidates],
            recommendation=task.rec.name if task.rec is not None else None,
            decision=session.decision
            if hasattr(session, "decision")
            else "automatic"
            if session.config["quiet"]
            else None,
            release_id=release_id(task.match.info) if task.match else None,
            provider=task.match.info.data_source if task.match else None,
        )
        if task.skip:
            job["content"] = reviewable(job, task)
            reason = getattr(session, "reason", None) or "skipped"
            changed = reason == "source_changed"
            quiet = session.config["quiet"]
            if (
                silent
                and not changed
                and (quiet or not task.candidates)  # Otherwise the user skipped it.
            ):
                emit(job, "failed", "provider_failure")
                return
            if quiet and reason == "skipped":
                reason = "weak" if task.candidates else "empty_results"
            broken = getattr(session, "broken", None)
            if broken and job["content"]:
                # A duplicate from here on, with the same choice to replace it.
                job.update(release_id=session.release, provider=session.provider)
                emit(job, "duplicate", "download_found", duplicates=[broken.id])
            else:
                emit(job, "needs_review", reason)
        else:
            emit(job, "importing")

    @passive
    def imported(self, lib, album):
        for task, job in list(self.pending.items()):
            # The event has no task parameter. Beets passes the task's album object.
            if getattr(task, "album", None) is album:
                del self.pending[task]
                if "request" in job:
                    # The worker checks the files before calling this imported.
                    job["receipt"] = album.id
                    job["stored"] = stored(album)
                    publish(job["id"] + ".json", job)
                    break
                emit(
                    job,
                    "imported",
                    album_id=album.id,
                    stored=stored(album),
                    release_id=album.mb_albumid or None,
                    provider=album.get("data_source"),
                )
                break

    @passive
    def finished(self, lib, paths):
        for task, job in self.pending.items():
            if task.duplicate_action is DuplicateAction.SKIP:
                emit(
                    job,
                    "duplicate",
                    "duplicate",
                    duplicates=[a.id for a in task.find_duplicates(lib)],
                    content=reviewable(job, task),
                )
            elif job["history"][-1]["status"] not in (
                "needs_review",
                "duplicate",
                "failed",
            ):
                emit(job, "failed", "incomplete")
        self.pending.clear()
        self.errors.active.clear()

    def commands(self):
        cmd = ui.Subcommand(
            "inbox-snapshot",
            help="Report recent library additions and historical skips",
        )
        cmd.parser.add_option("--skip-log")
        cmd.parser.add_option("--downloads", default="/downloads")
        cmd.func = self.snapshot
        return [cmd]

    def snapshot(self, lib, opts, args):
        albums = sorted(
            lib.albums(), key=lambda album: (album.added, album.id), reverse=True
        )
        recent = []
        for album in albums[:24]:
            items = list(album.items())
            if items:
                recent.append(
                    dict(
                        id=album.id,
                        added=datetime.fromtimestamp(album.added, UTC).isoformat(),
                        release_id=album.mb_albumid or None,
                        artwork=cover(album.art_filepath),
                        **metadata(album, items),
                    )
                )
        skips = (
            historical(Path(opts.skip_log), Path(opts.downloads), albums)
            if opts.skip_log
            else []
        )
        publish("library.json", {"at": now(), "albums": recent, "skips": skips})


def lookalikes(albums, job, item):
    """Albums in the library that a source may already be."""
    return [
        a.id
        for a in albums
        if (a.mb_albumid and a.mb_albumid == item.mb_albumid)
        or (
            a.album
            and a.albumartist
            and (a.albumartist, a.album) == (job["artist"], job["title"])
        )
    ]


def historical(log, root, albums):
    # A prior skip says nothing about a later import, or whether the files changed.
    root = root.resolve()
    sources = set()
    for line in log.read_text().splitlines():
        kind, _, name = line.partition(" ")
        if kind in ("skip", "duplicate-skip") and name:
            path = Path(name)
            # Beets logs every folder of an album that has several.
            first, *rest = map(Path, name.split("; "))
            if rest and not path.exists() and all(p.is_absolute() for p in rest):
                path = first
            if (
                path.is_absolute()
                and path.resolve().is_relative_to(root)
                and not path.is_symlink()
            ):
                sources.add(path)
    results = []
    for path in sorted(sources):
        job = {
            "id": "skip-" + hashlib.sha256(os.fsencode(path)).hexdigest(),
            "source": str(path),
            "title": path.name,
        }
        reason = "source_missing"
        if path.is_dir():
            reason = "historical_skip"
            items = [
                Item.from_path(os.fsencode(p))
                for p in sorted(path.iterdir())
                if p.suffix.lower() in AUDIO and p.is_file() and not p.is_symlink()
            ]
            if items:
                job.update(source_data([path], items))
                if matches := lookalikes(albums, job, items[0]):
                    reason = "possible_match"
                    job["duplicates"] = matches
        job["history"] = [{"status": "needs_review", "reason": reason}]
        results.append(job)
    return results


def watch_job():
    key = UUID(os.environ["BEETS_UI_ATTEMPT"]).hex
    return json.loads((FEED / (key + ".json")).read_bytes())


def report():
    """Optional reports for a one-directory watcher. No command execution."""
    parser = argparse.ArgumentParser(description=report.__doc__)
    parser.add_argument("stage", choices=["waiting", "queued", "failed", "finished"])
    parser.add_argument("source", type=Path, nargs="?")
    args = parser.parse_args()
    if args.stage == "waiting":
        if not args.source or not args.source.is_absolute():
            parser.error("waiting requires an absolute source path")
        job = {"id": uuid4().hex, "source": str(args.source), "history": []}
        emit(job, "waiting")
        print(job["id"])
        return
    job = watch_job()
    status = job["history"][-1]["status"]
    if status not in ("waiting", "queued", "matching", "importing"):
        return
    if args.stage == "queued" and status == "waiting":
        origin = (Path(job["source"]) / "origin.yaml").is_file()
        emit(job, "queued", None if origin else "missing_origin", origin=origin)
    elif args.stage == "failed":
        emit(job, "failed", "command_failed")
    elif args.stage == "finished":
        if status in ("waiting", "queued"):
            emit(job, "needs_review", "no_task")
        else:
            emit(job, "failed", "incomplete")


if __name__ == "__main__":
    report()
