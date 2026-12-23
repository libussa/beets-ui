"""Private worker for Beets 2.15.0. Imports a release the user has reviewed
or the files as they are, or matches a source again for another review.

`beet worker` serves requests and runs one import at a time. Each import gets
its own Beets process, because some plugins only finish their work on exit.
Reports in the feed are the only state, so a restart can settle old attempts.
"""

import fcntl
import hmac
import json
import os
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID, uuid4

from beets import config, logging, plugins, ui
from beets.autotag.match import Recommendation
from beets.dbcore.query import PathQuery
from beets.importer import Action, DuplicateAction, ImportAbortError, ImportSession
from beets.importer.state import ImportState
from beets.importer.tasks import ImportTaskFactory
from beets.library import Item, ReadError
from beetsplug import library, missed, refresh, removal, repair
from beetsplug.inbox import (
    AUDIO,
    FEED,
    as_is,
    base,
    candidate,
    content,
    discs,
    emit,
    publish,
    release_id,
    stored,
)
from beetsplug.removal import Refused
from beetsplug.scan import Scan
from requests import RequestException

log = logging.getLogger("beets")
STAMP = "beets_ui_attempt"  # Item attribute, never written to files
# What each operation records as the origin of the decision
DECISIONS = {"accept": "manual", "as-is": "as-is", "retry": None}
SETTLED = ("needs_review", "duplicate", "failed", "imported")
PAUSE = FEED / "paused"  # Exists while imports are paused, also across restarts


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
    same = (
        album
        and (album.mb_albumid or None) == job["release_id"]
        and album.added <= ended
    )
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


def reviewed(job, release):
    return next(
        (c for c in job.get("candidates", []) if c["release_id"] == release), None
    )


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


class ReviewSession(ImportSession):
    def __init__(self, lib, job):
        self.folders = discs(Path(job["source"]))
        super().__init__(lib, None, [os.fsencode(folder) for folder in self.folders])
        self.job = job  # The observer reports to this attempt.
        self.reviewed = folders(job)  # Before the observer updates them
        self.joined = False
        self.operation = job["request"]["operation"]
        self.decision = DECISIONS[self.operation]
        self.release = job["request"]["release"]
        if self.operation == "accept":
            self.agreed = shown(reviewed(job, self.release))
        self.existing = job["request"].get("existing")
        # Beets reads the tags after this. Nobody will look at an automatic import.
        automatic = job["auto_import"] and job["retries"]
        self.found = content(self.folders) if automatic else None
        self.reason = None
        self.broken = None  # The album to compare this download with
        self.imported = None

    def choose_match(self, task):
        if os.fsdecode(task.paths[0]) != self.job["source"]:
            return Action.SKIP  # Another album in a subdirectory
        if self.operation == "retry":
            # Even a strong match waits for the user, unless the watcher would
            # have imported it had the provider answered.
            if self.release:
                # Another provider can mistake the ID for one of its own.
                loaded = any(release_id(match.info) for match in task.candidates)
                self.reason = "release_loaded" if loaded else "release_missing"
                return Action.SKIP
            self.reason = "no_match"
            if task.candidates:
                strong = task.rec == Recommendation.strong
                self.reason = "strong_match" if strong else "weak"
                best = task.candidates[0]
                unattended = self.job["auto_import"] and self.job["retries"]
                if strong and unattended and release_id(best.info):
                    if not self.found or content(self.folders) != self.found:
                        self.reason = "source_changed"
                        return Action.SKIP
                    self.decision = "automatic"
                    return self.take(task, best)
            return Action.SKIP
        # Checked here because a lookup can take long enough for files to change.
        if [str(folder) for folder in self.folders] != self.reviewed or content(
            self.folders
        ) != self.job["content"]:
            self.reason = "source_changed"
            return Action.SKIP
        if self.operation == "as-is":
            # Plugins such as originquery replace tags in memory for the lookup.
            for item in task.items:
                item.read()
                item[STAMP] = self.job["id"]
            # Beets looks for duplicates by the most common tags, but may store others.
            vars(task).pop("source", None)
            album = as_is([], task.items)
            stored = {"artist": album["artist"], "album": album["title"]}
            task.source = task.source._replace(data={**task.source.data, **stored})
            self.reason = "as-is"
            self.imported = task.paths
            return Action.ASIS
        self.reason = "release_missing"
        for match in task.candidates:
            if release_id(match.info) == self.release:
                if shown(candidate(match, base(self.folders))) == self.agreed:
                    return self.take(task, match)
                self.reason = "release_changed"
        return Action.SKIP

    def take(self, task, match):
        # Stored with the album, in the transaction that adds it.
        match.info[STAMP] = self.job["id"]
        self.imported = task.paths
        return match

    def join(self, task):
        """Beets reads one folder at a time. Turn its first task into the whole
        album, starting at the source, and drop the tasks of the other discs."""
        if len(self.folders) == 1:
            return None
        if self.joined:
            return []
        self.joined = True
        task.paths, task.items = [], []
        for folder in map(os.fsencode, self.folders):
            factory = ImportTaskFactory(folder, self)
            task.paths.append(folder)
            for found, files in factory.paths():
                task.paths += [path for path in found if path != folder]
                task.items += filter(None, map(factory.read_item, files))
        return None

    def get_duplicate_action(self, task, found_duplicates):
        """Never the configured policy. Beets would delete the old album before it
        copies the new one, so a replacement keeps both until that is done."""
        known = {album.id for album in found_duplicates} <= {*self.job["duplicates"]}
        return DuplicateAction.KEEP if self.existing and known else DuplicateAction.SKIP

    def separate(self, lib, task):
        """Stop before any file is copied into the folder of another album, where
        the new cover would overwrite the old one."""
        album = task.album
        taken = {
            os.path.realpath(library.located(lib, path).parent)
            for path in removal.others(lib, album)
        }
        for item in task.imported_items():
            if os.path.realpath(Path(os.fsdecode(item.destination())).parent) in taken:
                album.remove(delete=False)
                emit(self.job, "duplicate", "same_folder")
                raise ImportAbortError


def run(lib, key):
    """Handle one queued request. Runs in its own process, holding the lock."""
    fcntl.flock(int(os.environ["BEETS_UI_LOCK_FD"]), fcntl.LOCK_EX | fcntl.LOCK_NB)
    if key.startswith(removal.PREFIX):
        return removal.run(lib, key, {f for job in attempts() for f in covers(job)})
    if key.startswith(repair.COVER):
        return repair.cover(lib, key)
    if key.startswith(repair.REFRESH):
        return refresh.run(lib, key)
    bring(lib, key)


def bring(lib, key):
    """Import or match one attempt."""
    job = read(key)
    broken = recovering(lib, job)
    # An album from an earlier attempt may no longer look like this one.
    for earlier in attempts():
        if covers(earlier) & covers(job) and (album := added(lib, earlier)):
            if broken and album.id == broken.id:
                continue  # The user compares it with its own download.
            done = earlier["history"][-1]["status"] == "imported"
            if done:  # The same download, so there is nothing to choose between.
                emit(job, "duplicate", "duplicate", duplicates=[album.id], content=None)
            else:
                emit(job, "failed", "partial_import", duplicates=[album.id])
            return
    # Beets treats a source the library already names as a reimport and replaces
    # those rows. An interrupted import leaves such rows, stamped by us.
    rows = sourced(lib, job)
    if rows or any(lib.contains(Path(folder)) for folder in folders(job)):
        ours = any(item.get(STAMP) for item in rows)
        emit(
            job,
            "failed",
            "partial_import" if ours else "source_in_library",
            duplicates=sorted({item.album_id for item in rows if item.album_id}),
        )
        return
    if not all(Path(folder).is_dir() for folder in folders(job)):
        emit(job, "needs_review", "source_missing", content=None)
        return
    if old := replaced(job):
        # Better to find out now than with both albums in the library.
        sources = {folder for earlier in attempts() for folder in covers(earlier)}
        if reason := removal.obstacle(lib, old["album"], old["revision"], sources):
            emit(job, "duplicate", reason)
            return
    release = job["request"]["release"]
    incremental = config["import"]["incremental"].get(bool)
    config["threaded"] = False
    # Otherwise an outage looks like a missing release. When matching, one failing
    # provider must not hide what the others found. As-is needs none of them.
    config["raise_on_error"] = bool(release)
    if release:
        # These settings would hide the one release the user named.
        config["match"]["ignored"] = []
        config["match"]["required"] = []
    config["import"].set_args(
        {
            "autotag": True,
            # Never touch the download. A configured reflink still applies.
            "copy": True,
            "delete": False,
            "group_albums": False,
            "hardlink": False,
            # The watcher may have recorded its skip as done.
            "incremental": False,
            "link": False,
            "move": False,
            "pretend": False,
            "quiet": True,
            "resume": False,
            "search_ids": [release] if release else [],
            "singletons": False,
            "timid": False,
        }
    )
    # This plugin deletes the download itself, whatever the import settings say.
    config["convert"]["delete_originals"] = False
    session = ReviewSession(lib, job)
    if session.operation == "retry":
        session.broken = broken
    try:
        session.run()
    except (RequestException, ConnectionError):
        if session.reason:
            raise  # After the choice, so the library may have changed.
        emit(job, "failed", "provider_failure")
        return
    if not session.reason:
        emit(job, "needs_review", "no_task", content=None)
    if incremental and "receipt" in job:
        ImportState().history_add(session.imported)
        # The watcher may take the discs one by one.
        for folder in session.folders:
            ImportState().history_add([os.fsencode(folder)])
    plugins.send("import", lib=lib, paths=session.paths)


def intact(lib, item, release=None):
    """Whether Beets finished copying this item, and tagging it with a release."""
    if not lib.contains(item.filepath) or not item.filepath.is_file():
        return False
    try:
        tagged = Item.from_path(item.path).mb_albumid
    except ReadError:
        return False
    return not release or tagged == release


def settle(lib, key):
    """Decide what an attempt did from the library, not from how it ended."""
    job = read(key)
    if job["history"][-1]["status"] in SETTLED:
        return
    album = stamped(lib, key)
    if not album:
        # Past the choice, an album could have been added and since replaced.
        started = "receipt" in job or job["history"][-1]["status"] == "importing"
        emit(job, "failed", "outcome_unknown" if started else "interrupted")
        return
    # Beets adds the album before it copies and tags the files. An automatic
    # import names no release in its request, only the one it chose.
    release = job["request"]["release"] or job["release_id"]
    items = list(album.items())
    # Without a receipt, the tags show whether writing finished. With one it did,
    # and a plugin such as zero may have left the release out on purpose.
    writes = config["import"]["write"].get(bool)
    expected = release if writes and "receipt" not in job else None
    count = len(reviewed(job, release)["mapping"]) if release else job["tracks"]
    if len(items) == count and all(intact(lib, item, expected) for item in items):
        reason = None if "receipt" in job else "recovered"
        release = release or album.mb_albumid or None
        fields = {"album_id": album.id, "release_id": release, "duplicates": []}
        fields["stored"] = job.get("stored") or stored(album)
        emit(job, "imported", reason, **fields)
    else:
        emit(job, "failed", "partial_import", duplicates=[album.id])


def lookup_failed(job):
    """A failed import the user confirmed does not count. It keeps its review."""
    reason = job["history"][-1]["reason"]
    return (
        # A restart must not end the automatic retries early.
        (reason == "provider_failure" or reason == "interrupted" and job.get("retries"))
        and job.get("request", {}).get("operation", "retry") == "retry"
    )


def unattended(job, jobs):
    """Whether only failed lookups kept the watcher from deciding on this album.
    Once the user has had a review of it, or asked for a release, they decide."""
    return not job.get("recovers") and all(
        lookup_failed(other)
        and not other.get("request", {}).get("release")
        # A report of the watcher, rather than of an import someone attended
        and ("request" in other or other.get("decision") == "automatic")
        for other in jobs
        if covers(other) & covers(job)
    )


class Worker:
    def __init__(self, lib, lock, delays=(), downloads=(), age=3600):
        self.lib = lib
        self.lock = lock
        self.downloads = downloads
        self.age = age  # Seconds without a change before a download counts
        self.delays = [timedelta(minutes=minutes) for minutes in delays]
        self.held = None  # The open lock file, while imports are paused
        self.ready = None  # The same, for the automatic retry about to run
        self.resumed = 0
        self.backoff = 0  # No automatic retry before this time
        self.allow()
        self.stopping = False
        repair.forget()
        self.queue = queue.Queue()
        self.deciding = threading.RLock()
        self.scan = Scan(lib, age)
        self.interrupted = [
            job["id"]
            for job in attempts()
            if "request" in job and job["history"][-1]["status"] not in SETTLED
        ] + removal.unfinished()

    def stop(self, *_):
        self.stopping = True
        self.queue.put(None)

    def request(self, operation, key, release=None, existing=None, automatic=False):
        """Queue an attempt, once per job. A retry can load one named release. To
        import a duplicate, say what happens to the album already there."""
        request = {"job": key, "operation": operation, "release": release}
        if existing:
            request["existing"] = existing
        with self.deciding:
            jobs = attempts()
            for job in jobs:
                if job.get("request", {}).get("job") == key:
                    if job["request"] != request:
                        raise Refused("already_decided")
                    return job["id"]
            job = next((job for job in [*jobs, *skips()] if job["id"] == key), None)
            if not job:
                raise Refused("unknown_job")
            if latest(jobs).get(job["source"], job)["id"] != key:
                raise Refused("superseded")
            status = job["history"][-1]["status"]
            if operation != "retry":
                expected = ("duplicate",) if existing else ("needs_review", "failed")
                if status not in expected or not job.get("content"):
                    raise Refused("not_reviewable")
                replacing = existing not in (None, "keep")
                if replacing and existing["album"] not in job["duplicates"]:
                    raise Refused("unknown_album")
                if release and not reviewed(job, release):
                    raise Refused("unknown_release")
                # Every untitled album would look like a duplicate of the first.
                if operation == "as-is" and not job["as_is"]["title"]:
                    raise Refused("untitled")
            elif status not in ("needs_review", "failed", "duplicate") and not (
                # The user deleted what it imported, perhaps to choose again.
                status == "imported" and not added(self.lib, job)
            ):
                raise Refused("not_retryable")
            else:
                # Review all discs together, whichever of them was reported.
                found = [str(folder) for folder in discs(Path(job["source"]))]
                covered = sorted(covers(job))
                job = {**job, "source": found[0], "folders": found, "covers": covered}
            attempt = {
                **job,
                "id": uuid4().hex,
                "request": request,
                "decision": DECISIONS[operation],
                "release_id": release if operation == "accept" else None,
                "duplicates": job["duplicates"] if existing else [],
                # Automatic ones in a row. A request from the user starts over.
                "retries": job.get("retries", 0) + 1 if automatic else 0,
                # Only an automatic one imports, but one from the user that
                # fails as well must not end that.
                "auto_import": operation == "retry"
                and not release
                and unattended(job, jobs),
                "history": [],
            }
            attempt.pop("receipt", None)
            attempt.pop("retry_at", None)
            attempt.pop("hold", None)
            attempt.pop("removal", None)
            attempt.pop("album_id", None)
            attempt.pop("stored", None)
            emit(attempt, "queued")
            self.queue.put(attempt["id"])
            return attempt["id"]

    def delete(self, album, revision):
        with self.deciding:
            key, new = removal.prepare(self.lib, album, revision)
            if new:
                self.queue.put(key)
            return key

    def cover(self, album):
        """Queue fetching the cover of one album, unless that is already so."""
        with self.deciding:
            key = f"{repair.COVER}{album}"
            if (last := repair.told(key)) and last["status"] in ("queued", "running"):
                return
            repair.coverable(self.lib, album)
            token = uuid4().hex
            repair.tell(key, "queued", id=token)
            self.queue.put(f"{key}-{token}")

    def find(self, album):
        """Look for the download of an album beside the imports. It only reads."""
        with self.deciding:
            key = f"{repair.FIND}{album}"
            if (last := repair.told(key)) and last["status"] == "running":
                return
            if not self.lib.get_album(album):
                raise Refused("unknown_album")
            repair.tell(key, "running")
        threading.Thread(target=self.seek, args=(key, album), daemon=True).start()

    def seek(self, key, album):
        try:
            album = self.lib.get_album(album)
            known = {
                folder
                for job in attempts()
                if (found := added(self.lib, job)) and found.id == album.id
                for folder in covers(job)
            }
            found = repair.find(self.lib, album, self.downloads, known)
            if not found:
                return repair.tell(key, "not_found")
            folders, helps = found
            if not helps:
                return repair.tell(key, "no_better", folder=library.shown(folders[0]))
            repair.tell(key, "done", attempt=self.recover(album, folders))
        except Refused as error:
            repair.tell(key, "failed", reason=str(error))
        except Exception as error:  # noqa: BLE001 - never leave it running
            log.warning(f"Could not look for a download ({type(error).__name__})")
            repair.tell(key, "failed")

    def refresh(self, album):
        """Look up the release of an album beside the imports, for a preview."""
        with self.deciding:
            key = f"{repair.REFRESH}{album}"
            if (last := repair.told(key)) and last["status"] in refresh.BUSY:
                return
            refresh.readied(self.lib, album)
            token = uuid4().hex
            repair.tell(key, "looking", id=token)
        threading.Thread(target=self.compare, args=(album, token), daemon=True).start()

    def compare(self, album, token):
        key = f"{repair.REFRESH}{album}"
        try:
            refresh.preview(self.lib, album, token)
        except Refused as error:
            repair.tell(key, "failed", id=token, reason=str(error))
        except Exception as error:  # noqa: BLE001 - never leave it looking
            log.warning(f"Could not compare the metadata ({type(error).__name__})")
            repair.tell(key, "failed", id=token)

    def retag(self, album, preview):
        """Queue writing the changes of one preview, as the user saw them."""
        with self.deciding:
            key = f"{repair.REFRESH}{album}"
            last = repair.told(key)
            if not last or last["id"] != preview:
                raise Refused("preview_gone")
            if last["status"] != "ready":
                return  # Already asked for
            publish(key, {**last, "status": "queued"})
            self.queue.put(f"{key}-{preview}")

    def recover(self, album, found):
        """Match a download again, to compare it with the album it came from."""
        with self.deciding:
            whole = [str(folder) for folder in discs(found[0])]
            covered = sorted({*whole, *map(str, found)})
            jobs = latest(attempts())
            for job in filter(None, map(jobs.get, covered)):
                if job["history"][-1]["status"] not in SETTLED:
                    raise Refused("not_settled")
            try:
                release = str(UUID(album.mb_albumid or ""))
            except ValueError:
                release = None  # From another provider, or none
            attempt = {
                "id": uuid4().hex,
                "source": whole[0],
                "folders": whole,
                "covers": covered,
                "artist": album.albumartist,
                "title": album.album,
                "request": {"job": None, "operation": "retry", "release": release},
                "recovers": {"album": album.id, "added": album.added},
                "duplicates": [album.id],
                "retries": 0,
                "auto_import": False,
                "history": [],
            }
            emit(attempt, "queued")
            self.queue.put(attempt["id"])
            return attempt["id"]

    def replace(self, key):
        """Queue the deletion of the album a verified import replaces. After a
        crash both stay, and the user can delete the old one from the library."""
        job = read(key)
        old = replaced(job)
        # Without a receipt, some plugins may not have finished their work.
        if not old or not job.get("album_id") or "receipt" not in job:
            return
        with self.deciding:
            try:
                removed, new = removal.prepare(
                    self.lib, old["album"], old["revision"], job["album_id"]
                )
            except (Refused, sqlite3.Error, OSError) as error:
                log.warning(f"Kept the replaced album ({type(error).__name__})")
                return
            publish(key + ".json", {**job, "removal": removed})
            if new:
                self.queue.put(removed)

    def hold(self, key, hold):
        """Hold back automatic retries, until a time or for good, or release them."""
        with self.deciding:
            jobs = attempts()
            job = next((job for job in jobs if job["id"] == key), None)
            if not job:
                raise Refused("unknown_job")
            if latest(jobs)[job["source"]] is not job:
                raise Refused("superseded")
            if job["history"][-1]["status"] not in SETTLED:
                raise Refused("not_settled")
            if job.get("hold") != hold:
                publish(key + ".json", {**job, "hold": hold})
        self.queue.put(None)  # Look again at what is due.

    def allow(self):
        """Give the UI time to say what the user set aside in the meantime."""
        if self.delays:
            grace = min(60, self.delays[0].total_seconds())
            self.backoff = max(self.backoff, time.time() + grace)

    def pause(self, paused):
        """Make the watcher and automatic retries wait. Requests still run."""
        with self.deciding:
            if paused and not PAUSE.exists():
                publish(PAUSE.name, b"")
            elif not paused and PAUSE.exists():
                PAUSE.unlink()
                self.resumed = time.time()
                self.allow()
        self.queue.put(None)  # Take or release the lock now.

    def keep(self):
        """Hold the watcher's lock exactly while paused. An import that is running
        finishes first. Returns whether that is done."""
        if not PAUSE.exists():
            if self.held:
                self.held.close()
                self.held = None
        elif not self.held:
            self.held = self.take()
            return bool(self.held)
        return True

    def take(self):
        """The open lock file, or None when an import is running."""
        file = open(self.lock, "rb")  # noqa: SIM115
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.close()
            return None
        return file

    def schedule(self):
        """Queue a failed lookup that is due. Returns how long to wait for more.
        It plans them during a pause too, as the UI only holds planned ones."""
        waiting = []
        jobs = attempts()
        followed = {job["request"]["job"] for job in jobs if "request" in job}
        newest = latest(jobs)
        for job in jobs:
            retries = job.get("retries", 0)
            if (
                lookup_failed(job)
                and newest[job["source"]] is job
                # Bringing in other discs could replace a review of them.
                and folders(job) == [str(f) for f in discs(Path(job["source"]))]
                and job["id"] not in followed
                and retries < len(self.delays)
            ):
                if "retry_at" not in job:
                    failed = datetime.fromisoformat(job["history"][-1]["at"])
                    job["retry_at"] = (failed + self.delays[retries]).isoformat()
                    job["auto_import"] = unattended(job, jobs)
                    publish(job["id"] + ".json", job)
                due = datetime.fromisoformat(job["retry_at"]).timestamp()
                if hold := job.get("hold"):
                    if not hold["until"]:
                        continue
                    due = max(due, datetime.fromisoformat(hold["until"]).timestamp())
                waiting.append((due, job["id"], job))
        if not waiting:
            return 60
        due, key, job = min(waiting)
        wait = max(due, self.backoff) - time.time()
        if wait <= 0:
            if PAUSE.exists():
                return 60
            # Once queued it can no longer be set aside, so do not queue it to
            # wait for the watcher.
            self.ready = self.take()
            if not self.ready:
                return 2
            release = job.get("request", {}).get("release")
            try:
                self.request("retry", key, release, automatic=True)
            except BaseException:
                self.release()
                raise
        return min(max(wait, 1), 60)

    def release(self):
        self.ready.close()
        self.ready = None

    def next(self):
        """The next request, or an automatic retry when nothing else waits."""
        while not self.stopping:
            wait = 60
            kept = self.keep()
            if self.queue.empty():
                try:
                    with self.deciding:
                        wait = self.schedule()
                except (Refused, OSError) as error:
                    log.warning(f"No automatic retry ({type(error).__name__})")
            try:
                if key := self.queue.get(timeout=wait if kept else 0.5):
                    return key
            except queue.Empty:
                pass
        return None

    @contextmanager
    def idle(self):
        """Hold the lock, or raise BlockingIOError when an import is running. The
        watcher still has to take what landed during a pause, so allow it time."""
        if PAUSE.exists() or time.time() - self.resumed < self.age:
            raise BlockingIOError
        with open(self.lock, "rb") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.deciding:
                yield

    def close(self):
        """Settle imports outside the worker that ended without a word. One that
        someone runs by hand takes no lock, so give it time. It can still report."""
        with self.idle():
            for job in attempts():
                status, at = job["history"][-1]["status"], job["history"][-1]["at"]
                silent = time.time() - datetime.fromisoformat(at).timestamp()
                running = status in ("matching", "importing")
                if "request" in job or not running or silent < self.age:
                    continue
                # Left when Beets added the album but did not copy its files.
                rows = sourced(self.lib, job)
                if status == "matching":
                    emit(job, "failed", "interrupted")
                elif rows:
                    found = sorted({item.album_id for item in rows if item.album_id})
                    emit(job, "failed", "partial_import", duplicates=found)
                else:
                    emit(job, "failed", "outcome_unknown")

    def look(self):
        """Report downloads that neither the watcher nor the user brought in."""

        def known():
            reported = {f for job in [*attempts(), *skips()] for f in covers(job)}
            return reported | missed.imported()

        found = list(missed.find(self.downloads, known(), self.age))
        if not found:
            return
        albums = list(self.lib.albums())
        reports = [missed.describe(albums, *download) for download in found]
        with self.idle():  # An import that is running may have one of these.
            taken = known()
            for job in filter(None, reports):
                if not taken & covers(job):
                    missed.report(job)

    def watch(self):
        """Check at the start, then as often as a download needs to settle."""
        while not self.stopping:
            wait = self.age
            try:
                self.close()
                self.look()
            except BlockingIOError:
                wait = min(60, self.age)
            except Exception as error:  # noqa: BLE001
                log.warning(f"Could not check the downloads ({type(error).__name__})")
            time.sleep(wait)

    @contextmanager
    def locked(self):
        """Wait for the lock shared with the watcher. Yields None when stopping."""
        if self.held:
            yield self.held.fileno()
            return
        if self.ready:
            try:
                yield self.ready.fileno()
            finally:
                self.release()
            return
        with open(self.lock, "rb") as file:
            while not self.stopping:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    time.sleep(0.5)
                else:
                    yield file.fileno()
                    return
            yield None

    def settle(self, key):
        """One attempt must never stop the worker from serving the others."""
        if key.startswith((repair.COVER, repair.REFRESH)):
            repair.settle(key)
            return
        deletion = key.startswith(removal.PREFIX)
        try:
            (removal.settle if deletion else settle)(self.lib, key)
        except Exception as error:  # noqa: BLE001
            log.error(f"Could not settle {key} ({type(error).__name__})")
            emit(read(key), "failed", "outcome_unknown")

    def work(self):
        for key in self.interrupted:
            with self.locked() as fd:
                if fd is not None:
                    self.settle(key)
        # Repeat global options, so the import uses this library.
        command = [sys.executable, *sys.argv[: sys.argv.index("worker")], "worker"]
        while (key := self.next()) and not self.stopping:
            with self.locked() as fd:
                if fd is None:
                    return
                # The child inherits the lock and keeps it if this process dies.
                # Its own session keeps a stop signal from cutting an import short.
                subprocess.run(
                    [*command, "--run", key],
                    env={**os.environ, "BEETS_UI_LOCK_FD": str(fd)},
                    pass_fds=[fd],
                    stdin=subprocess.DEVNULL,  # Nobody can answer a plugin.
                    start_new_session=True,
                    check=False,
                )
                self.settle(key)
                if key.startswith((repair.COVER, repair.REFRESH)):
                    continue
                # Still under the lock, so the new album is the one just checked.
                self.replace(key)
            job = read(key)
            if job.get("retries") and lookup_failed(job):
                # The provider may be down for every album, so do not try them all.
                self.backoff = time.time() + self.delays[0].total_seconds()


def handler(worker, token):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def allowed(self):
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def do_GET(self):
            if not self.allowed():
                return self.reply(401, error="unauthorized")
            url = urlsplit(self.path)
            try:
                if url.path.startswith("/files/"):
                    answer = files(url.path.removeprefix("/files/"))
                elif url.path.startswith("/repairs/"):
                    answer = repair.read(int(url.path.removeprefix("/repairs/")))
                elif url.path.startswith("/refresh/"):
                    answer = refresh.read(int(url.path.removeprefix("/refresh/")))
                elif url.path == "/pause":
                    answer = {"held": bool(worker.held)}
                elif url.path == "/scan":
                    answer = worker.scan.read()
                else:
                    params = dict(parse_qsl(url.query))
                    answer = library.get(worker.lib, url.path, params)
            except (ValueError, TypeError, OverflowError):
                return self.reply(400, error="invalid_request")
            except (sqlite3.Error, OSError) as error:
                log.warning(f"Could not read the library ({type(error).__name__})")
                return self.reply(503, error="library_unavailable")
            if not answer:
                return self.reply(404, error="not_found")
            if isinstance(answer, dict):
                return self.reply(200, **answer)
            data, kind = answer
            self.send(200, "image/" + kind.replace("jpg", "jpeg"), data)

        def do_POST(self):
            if not self.allowed():
                return self.reply(401, error="unauthorized")
            try:
                size = int(self.headers.get("Content-Length", 0))
                operation = self.path.removeprefix("/")
                if (
                    operation
                    not in (
                        *DECISIONS,
                        "hold",
                        "delete",
                        "pause",
                        "scan",
                        "cover",
                        "find",
                        "refresh",
                        "retag",
                    )
                    or not 0 < size < 1024
                ):
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if operation == "scan":
                    return self.answer(worker.scan.start)
                if operation == "retag":
                    album, preview = body["album"], body["preview"]
                    if type(album) is not int or not isinstance(preview, str):
                        raise TypeError
                    return self.answer(worker.retag, album, preview)
                if operation in ("cover", "find", "refresh"):
                    if type(body["album"]) is not int:
                        raise TypeError
                    return self.answer(getattr(worker, operation), body["album"])
                if operation == "delete":
                    album, revision = body["album"], body["revision"]
                    if type(album) is not int or not isinstance(revision, str):
                        raise TypeError
                    return self.answer(worker.delete, album, revision)
                if operation == "pause":
                    if type(body["paused"]) is not bool:
                        raise TypeError
                    return self.answer(worker.pause, body["paused"])
                key, release = body["job"], body.get("release")
                if operation == "hold" and (hold := body["hold"]) is not None:
                    until = hold["until"]
                    if until and not datetime.fromisoformat(until).tzinfo:
                        raise ValueError
                    hold = {"until": until}  # None holds them for good.
                if not isinstance(key, str) or operation == "as-is" and release:
                    raise TypeError
                if release or operation == "accept":
                    release = str(UUID(release))
                existing = body.get("existing")
                if existing not in (None, "keep"):
                    album, revision = existing["album"], existing["revision"]
                    if type(album) is not int or not isinstance(revision, str):
                        raise TypeError
                    existing = {"album": album, "revision": revision}
                if existing and operation not in ("accept", "as-is"):
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, error="invalid_request")
            if operation == "hold":
                return self.answer(worker.hold, key, hold)
            self.answer(worker.request, operation, key, release, existing)

        def answer(self, action, *args):
            try:
                self.reply(202, attempt=action(*args))
            except Refused as error:
                self.reply(409, error=str(error))

        def reply(self, status, **body):
            self.send(status, "application/json", json.dumps(body).encode())

        def send(self, status, kind, data):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler


class WorkerPlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.config.add(
            {
                "host": "127.0.0.1",
                "port": 8338,
                "lock": None,
                # Waits before each automatic retry of a failed lookup
                "retry_minutes": [10, 60, 360, 1440],
                # Where to look for downloads that were never imported
                "downloads": [],
                "missed_minutes": 60,
            }
        )
        self.register_listener("import_task_created", self.created)
        self.early_import_stages = [self.added]

    def added(self, session, task):
        if isinstance(session, ReviewSession) and session.existing:
            session.separate(session.lib, task)
            # Later stages can still change a field that the path uses.
            copy = task.manipulate_files

            def checked(*args, **kwargs):
                session.separate(session.lib, task)
                copy(*args, **kwargs)

            task.manipulate_files = checked

    def created(self, session, task):
        return session.join(task) if isinstance(session, ReviewSession) else None

    def commands(self):
        cmd = ui.Subcommand("worker", help="Run imports requested in the UI")
        cmd.parser.add_option("--run", metavar="ATTEMPT", help="internal")
        cmd.func = self.start
        return [cmd]

    def start(self, lib, opts, args):
        if opts.run:
            return run(lib, opts.run)
        token = os.getenv("BEETS_UI_WORKER_TOKEN")
        if not token:
            raise ui.UserError("Set BEETS_UI_WORKER_TOKEN")
        # A mistyped path must not become a private lock that excludes nobody.
        lock = self.config["lock"].get() and self.config["lock"].as_filename()
        if not lock or not os.path.isfile(lock):
            raise ui.UserError("Set worker.lock to the watcher's existing lock file")
        downloads = self.config["downloads"].as_str_seq()
        if not all(map(os.path.isabs, downloads)):
            raise ui.UserError("Use absolute paths in worker.downloads")
        age = 60 * self.config["missed_minutes"].as_number()
        if age <= 0:
            raise ui.UserError("Set worker.missed_minutes above 0")
        delays = self.config["retry_minutes"].get(list)
        worker = Worker(lib, lock, delays, downloads, age)
        address = (self.config["host"].as_str(), self.config["port"].get(int))
        with ThreadingHTTPServer(address, handler(worker, token)) as server:
            signal.signal(signal.SIGTERM, worker.stop)
            signal.signal(signal.SIGINT, worker.stop)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            threading.Thread(target=worker.watch, daemon=True).start()
            worker.work()
            server.shutdown()
