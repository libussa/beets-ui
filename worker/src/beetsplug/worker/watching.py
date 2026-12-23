"""Import new downloads without being asked, as an option of the worker.

What is in the download folders when this is first turned on only ever gets
reported. The folders themselves are the list of what is new since, so nothing
that lands while the worker is down is lost.
"""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from beets import logging
from beetsplug.inbox import FEED, discs, emit, publish, source_data
from beetsplug.worker import missed
from beetsplug.worker.jobs import attempts, covers, folders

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


def baseline():
    """The folders that were there first, for each download folder."""
    try:
        return json.loads((FEED / BASELINE).read_bytes())
    except (OSError, ValueError):
        return {}  # Taken again, so nothing there is imported unasked.


def forget():
    """Leave nothing behind when turned off, as it can be off for long."""
    (FEED / BASELINE).unlink(missing_ok=True)
    for job in waiting():
        emit(job, "needs_review", "missed")


def waiting():
    """New downloads that were not queued yet, the oldest first."""
    return [
        job
        for job in attempts()
        if job.get("watched") and job["history"][-1]["status"] == "waiting"
    ]


class Watcher:
    def __init__(self, worker, settle, wait_for, wait):
        self.worker = worker
        self.settle = settle  # Seconds without a change
        self.wait_for = wait_for  # A file that lands after the music, or ""
        self.wait = wait  # Seconds to give that file
        self.old = baseline()
        self.seen = {}  # What each new download looked like, and since when
        self.problem = None
        self.looked = None
        self.began = time.time()

    def state(self):
        """Whether it works, and otherwise since when it does not."""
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
            time.sleep(min(POLL, self.settle))

    def look(self):
        """Report what is new, then queue what is ready. Returns what is wrong."""
        ready, problem = [], None
        for root in self.worker.downloads:
            try:
                if root in self.old:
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
        new = self.report(ready)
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
            job = {"id": uuid4().hex, "source": whole[0], "history": [], **found}
            job |= {"folders": whole, "covers": sorted(covered), "watched": True}
            emit(job, "waiting")
            known |= covered
        return new | {job["source"] for job in waiting()}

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
