"""Import new downloads, which a client announces or the worker finds itself.

Finding them is an option of the worker. What is in the download folders when this is first turned on only ever gets
reported. The folders themselves are the list of what is new since, so nothing
that lands while the worker is down is lost.
"""

import hashlib
import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from beets import logging
from beetsplug.inbox import AUDIO, FEED, discs, emit, publish, source_data
from beetsplug.worker import missed
from beetsplug.worker.jobs import Refused, attempts, covers, folders

log = logging.getLogger("beets")
BASELINE = "watched"  # Without .json, as it is no import report
POLL = 10  # Seconds between two looks, or less to settle sooner
STALLED = 300  # Seconds without a look, as when a disk does not answer


def below(root):
    """Every folder in a download folder. It fails rather than leave one out."""

    def fail(error):
        raise error

    return [
        os.path.join(parent, name)
        for parent, names, _ in os.walk(root, onerror=fail)
        for name in names
    ]


def grouped(paths):
    """The discs of an album, and every folder an import of it would read."""
    whole = [str(folder) for folder in discs(paths[0])]
    return whole, {*whole, *map(str, paths)}


def music(paths):
    """What tells the music in these folders from any other put in its place."""
    files = [file for path in sorted(paths) for file in sorted(Path(path).iterdir())]
    stats = [(str(f), f.stat()) for f in files if f.suffix.lower() in AUDIO]
    facts = [(name, stat.st_size, stat.st_mtime_ns) for name, stat in stats]
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


def baseline():
    """The folders that were there first, for each download folder."""
    try:
        return json.loads((FEED / BASELINE).read_bytes())
    except (OSError, ValueError):
        return {}  # Taken again, so nothing there is imported unasked.


def forget():
    """Leave nothing it found behind when turned off, as that can be for long."""
    (FEED / BASELINE).unlink(missing_ok=True)
    for job in waiting():
        if not job.get("announced"):
            emit(job, "needs_review", "missed")


def waiting():
    """New downloads that were not queued yet, the oldest first."""
    return [
        job
        for job in attempts()
        if job.get("watched") and job["history"][-1]["status"] == "waiting"
    ]


class Watcher:
    def __init__(self, worker, finds, settle, wait_for, wait):
        self.worker = worker
        self.finds = finds  # Or only takes what is announced
        self.settle = settle  # Seconds without a change
        self.wait_for = wait_for  # A file that lands after the music, or ""
        self.wait = wait  # Seconds to give that file
        if not finds:
            forget()
        self.old = baseline()
        self.announced = threading.Event()
        self.seen = {}  # What each new download looked like, and since when
        self.problem = None
        self.looked = None
        self.began = time.time()

    def state(self):
        """Whether finding works, and otherwise since when it does not."""
        if not self.finds:
            return None
        problem = self.problem
        if time.time() - (self.looked or self.began) > STALLED:
            problem = problem or {"error": "stalled"}
        if not problem or problem["error"] == "empty":
            return problem or {"error": None}
        at = self.looked and datetime.fromtimestamp(self.looked, UTC).isoformat()
        return {"folder": None, **problem, "at": at}

    def run(self):
        while not self.worker.stopping:
            try:
                self.problem = self.look()
            except Exception as error:  # noqa: BLE001 - it must keep watching
                log.warning(f"Could not watch the downloads ({type(error).__name__})")
                self.problem = {"error": "failed"}
            if not self.problem or self.problem["error"] == "empty":
                self.looked = time.time()
            self.announced.wait(min(POLL, self.settle))
            self.announced.clear()

    def look(self):
        """Report what is new, then queue what is ready. Returns what is wrong."""
        ready, problem = [], None
        for root in self.worker.downloads:
            try:
                if root in self.old or not self.finds:
                    os.listdir(root)
                elif found := below(root):
                    self.old[root] = found
                    publish(BASELINE, json.dumps(self.old).encode())
                else:
                    # Perhaps a disk that is not mounted. All of it would be new.
                    problem = problem or {"error": "empty", "folder": root}
                    continue
                ready.append(root)
            except OSError:
                problem = {"error": "missing", "folder": root}
        new = self.report(ready) if self.finds else {j["source"] for j in waiting()}
        self.queue(ready)
        self.seen = {key: seen for key, seen in self.seen.items() if key in new}
        return problem

    def takes(self, paths, known):
        """Whether an album is new. One with a disc that is not stays with the user."""
        old = {folder for found in self.old.values() for folder in found}
        watched = any(Path(root) in paths[0].parents for root in self.old)
        return watched and not grouped(paths)[1] & (old | known)

    def still(self, key, paths):
        """Whether the files have not changed for a while. This compares them, as
        a download can keep older file times."""
        files = [file for path in sorted(paths) for file in Path(path).iterdir()]
        stats = sorted((str(file), file.stat()) for file in files if file.is_file())
        look = [(name, stat.st_size, stat.st_mtime_ns) for name, stat in stats]
        now = time.monotonic()
        before, since = self.seen.get(key, (None, now))
        self.seen[key] = (look, since if look == before else now)
        return look == before and now - since >= self.settle

    def report(self, ready):
        """Let the user see new downloads that settled, also during a pause."""
        known, new = self.worker.known(), set()
        for paths, audio in missed.albums(ready):
            try:
                if not self.takes(paths, known):
                    continue
                whole, covered = grouped(paths)
                new.add(whole[0])
                if not self.still(whole[0], covered):
                    continue
                items = missed.read_all(audio)
                found = source_data([*map(Path, whole)], items) if items else {}
            except OSError:
                continue  # Still being moved
            self.add(whole, covered, found)
            known |= covered
        return new | {job["source"] for job in waiting()}

    def add(self, whole, covered, found, announced=None):
        """Let one download wait for its import, unless it is known by now."""
        with self.worker.deciding:
            if covered & self.worker.known():
                return None
            job = {"id": uuid4().hex, "source": whole[0], "history": [], **found}
            job |= {"folders": whole, "covers": sorted(covered), "watched": True}
            job["announced"] = announced  # What the music was then
            emit(job, "waiting")
            return job["id"]

    def announce(self, folder):
        """Take a download that a client says is finished, without waiting for it
        to settle. What was reported before stays with the user. Returns the first
        attempt, or None when all of it is known."""
        path = Path(os.path.normpath(folder))
        roots = [Path(root) for root in self.worker.downloads]
        inside = any(
            root in path.parents and path.resolve().is_relative_to(root.resolve())
            for root in roots
        )
        if not inside:
            raise Refused("outside_downloads")
        if not path.is_dir():
            raise Refused("no_folder")
        taken, found = [], False
        for paths, audio in missed.within(path):
            found = True
            whole, covered = grouped(paths)
            now = music(covered)
            with self.worker.deciding:
                early = [job for job in waiting() if covers(job) & covered]
                for job in early:
                    publish(job["id"] + ".json", {**job, "announced": now})
                    taken.append(job["id"])
            if early:
                continue
            items = missed.read_all(audio)
            data = source_data([*map(Path, whole)], items) if items else {}
            if key := self.add(whole, covered, data, announced=now):
                taken.append(key)
        if not found:
            raise Refused("no_album")
        self.announced.set()
        return taken[0] if taken else None

    def queue(self, ready):
        """Queue one download at a time, so requests of the user come between."""
        for job in waiting():
            if self.worker.busy():
                return
            source = Path(job["source"])
            root = next((r for r in ready if Path(r) in source.parents), None)
            if not root or not os.listdir(root):
                continue  # The disk rather than this download
            if not all(Path(folder).is_dir() for folder in folders(job)):
                emit(job, "needs_review", "source_missing")
                continue
            try:
                if job["announced"]:
                    if music(covers(job)) == job["announced"]:
                        self.worker.begin(job)
                    else:  # Nobody said that this is finished.
                        emit(job, "needs_review", "source_changed")
                    continue
                if not self.still(job["source"], covers(job)):
                    continue
            except OSError:
                continue
            landed = datetime.fromisoformat(job["history"][0]["at"]).timestamp()
            waited = time.time() - landed >= self.wait
            names = [Path(folder, self.wait_for) for folder in covers(job)]
            if self.wait_for and not waited and not any(n.is_file() for n in names):
                continue
            self.worker.begin(job)
