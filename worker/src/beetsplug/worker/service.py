"""Queue what the UI and the retries ask for, and run one import at a time."""

import fcntl
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from beets import logging
from beets.metadata_plugins import get_metadata_source
from beetsplug.inbox import FEED, discs, emit, publish
from beetsplug.worker import library, missed, refresh, removal, repair, session, tasks
from beetsplug.worker.jobs import (
    SETTLED,
    Refused,
    added,
    attempts,
    covers,
    folders,
    latest,
    lookup_failed,
    read,
    replaced,
    reviewed,
    skips,
    sourced,
    unattended,
)
from beetsplug.worker.scan import Scan
from beetsplug.worker.session import DECISIONS, WATCH

log = logging.getLogger("beets")
PAUSE = FEED / "paused"  # Exists while imports are paused, also across restarts

# What an attempt learned, which the next one for the same source starts without
OUTCOME = ("receipt", "retry_at", "hold", "removal", "album_id", "stored")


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
        tasks.forget()
        self.queue = queue.Queue()
        self.deciding = threading.RLock()
        self.scan = Scan(lib, age)
        self.watcher = None  # Takes new downloads
        self.interrupted = [
            job["id"]
            for job in attempts()
            if "request" in job and job["history"][-1]["status"] not in SETTLED
        ] + removal.unfinished()

    def stop(self, *_):
        self.stopping = True
        self.queue.put(None)

    def request(
        self,
        operation,
        key,
        release=None,
        provider=None,
        existing=None,
        automatic=False,
    ):
        """Queue an attempt, once per job. A retry can load one named release. To
        import a duplicate, say what happens to the album already there."""
        request = {"job": key, "operation": operation, "release": release}
        request["provider"] = provider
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
                if release and not reviewed(job, release, provider):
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
                "provider": provider if operation == "accept" else None,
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
            for outcome in OUTCOME:
                attempt.pop(outcome, None)
            emit(attempt, "queued")
            self.queue.put(attempt["id"])
            return attempt["id"]

    def busy(self):
        """Whether a new download has to wait before it is queued."""
        return PAUSE.exists() or not self.queue.empty()

    def begin(self, job):
        """Queue the first import of a new download. A strong match is imported,
        and anything else waits for the user."""
        with self.deciding:
            if PAUSE.exists():
                return
            others = [other for other in attempts() if other["id"] != job["id"]]
            job["request"] = {
                "job": None,
                "operation": WATCH,
                "release": None,
                "provider": None,
            }
            automatic = unattended(job, others)
            job |= {"duplicates": [], "retries": 0, "auto_import": automatic}
            emit(job, "queued", decision=None, release_id=None, provider=None)
            self.queue.put(job["id"])

    def delete(self, album, revision):
        with self.deciding:
            key, new = removal.prepare(self.lib, album, revision)
            if new:
                self.queue.put(key)
            return key

    def cover(self, album):
        """Queue fetching the cover of one album, unless that is already so."""
        with self.deciding:
            key = f"{tasks.COVER}{album}"
            if (last := tasks.told(key)) and last["status"] in ("queued", "running"):
                return
            repair.coverable(self.lib, album)
            token = uuid4().hex
            tasks.tell(key, "queued", id=token)
            self.queue.put(f"{key}-{token}")

    def find(self, album):
        """Look for the download of an album beside the imports. It only reads."""
        with self.deciding:
            key = f"{tasks.FIND}{album}"
            if (last := tasks.told(key)) and last["status"] == "running":
                return
            if not self.lib.get_album(album):
                raise Refused("unknown_album")
            tasks.tell(key, "running")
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
                return tasks.tell(key, "not_found")
            folders, helps = found
            if not helps:
                return tasks.tell(key, "no_better", folder=library.shown(folders[0]))
            tasks.tell(key, "done", attempt=self.recover(album, folders))
        except Refused as error:
            tasks.tell(key, "failed", reason=str(error))
        except Exception as error:  # noqa: BLE001 - never leave it running
            log.warning(f"Could not look for a download ({type(error).__name__})")
            tasks.tell(key, "failed")

    def refresh(self, album, switch=False):
        """Look up the release of an album beside the imports, for a preview. Or the
        same one on MusicBrainz, to switch to."""
        with self.deciding:
            key = f"{tasks.REFRESH}{album}"
            if (last := tasks.told(key)) and last["status"] in refresh.BUSY:
                return
            refresh.readied(self.lib, album)
            token = uuid4().hex
            tasks.tell(key, "looking", id=token)
        threading.Thread(
            target=self.compare, args=(album, token, switch), daemon=True
        ).start()

    def compare(self, album, token, switch):
        key = f"{tasks.REFRESH}{album}"
        try:
            refresh.preview(self.lib, album, token, switch)
        except Refused as error:
            tasks.tell(key, "failed", id=token, reason=str(error))
        except Exception as error:  # noqa: BLE001 - never leave it looking
            log.warning(f"Could not compare the metadata ({type(error).__name__})")
            tasks.tell(key, "failed", id=token)

    def retag(self, album, preview):
        """Queue writing the changes of one preview, as the user saw them."""
        with self.deciding:
            key = f"{tasks.REFRESH}{album}"
            last = tasks.told(key)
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
            release, provider = album.mb_albumid or None, refresh.provider(album)
            if not release or not get_metadata_source(provider):
                release = provider = None
            attempt = {
                "id": uuid4().hex,
                "source": whole[0],
                "folders": whole,
                "covers": covered,
                "artist": album.albumartist,
                "title": album.album,
                "request": {
                    "job": None,
                    "operation": "retry",
                    "release": release,
                    "provider": provider,
                },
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
            last = job.get("request", {})
            named = last.get("release"), last.get("provider")
            try:
                self.request("retry", key, *named, automatic=True)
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

    def known(self):
        """Every folder that was reported, or that Beets recorded as done."""
        reported = {f for job in [*attempts(), *skips()] for f in covers(job)}
        return reported | missed.imported()

    def look(self):
        """Report downloads that neither the watcher nor the user brought in."""
        known = self.known()
        found = [
            (folders, audio)
            for folders, audio in missed.find(self.downloads, known, self.age)
            if not self.watcher.takes(folders, known)
        ]
        if not found:
            return
        albums = list(self.lib.albums())
        reports = [missed.describe(albums, *download) for download in found]
        with self.idle():  # An import that is running may have one of these.
            taken = self.known()
            for job, download in zip(reports, found, strict=True):
                if job and not missed.reported(*download, taken):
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
        if key.startswith((tasks.COVER, tasks.REFRESH)):
            tasks.settle(key)
            return
        deletion = key.startswith(removal.PREFIX)
        try:
            (removal.settle if deletion else session.settle)(self.lib, key)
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
                if key.startswith((tasks.COVER, tasks.REFRESH)):
                    continue
                # Still under the lock, so the new album is the one just checked.
                self.replace(key)
            job = read(key)
            if job.get("retries") and lookup_failed(job):
                # The provider may be down for every album, so do not try them all.
                self.backoff = time.time() + self.delays[0].total_seconds()
