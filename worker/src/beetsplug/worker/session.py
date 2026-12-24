"""One import or match, in a Beets process of its own that holds the lock."""

import fcntl
import os
from pathlib import Path

from beets import config, plugins
from beets.autotag.match import Recommendation
from beets.importer import Action, DuplicateAction, ImportAbortError, ImportSession
from beets.importer.state import ImportState
from beets.importer.tasks import ImportTaskFactory
from beets.library import Item, ReadError
from beetsplug.inbox import (
    as_is,
    base,
    candidate,
    content,
    discs,
    emit,
    release_id,
    stored,
)
from beetsplug.worker import library, refresh, removal, repair, tasks
from beetsplug.worker.jobs import (
    SETTLED,
    STAMP,
    added,
    attempts,
    covers,
    folders,
    read,
    recovering,
    replaced,
    reviewed,
    shown,
    sourced,
    stamped,
)
from requests import RequestException

# What each operation records as the origin of the decision
DECISIONS = {"accept": "manual", "as-is": "as-is", "retry": None}

# Only the worker itself asks for this one, for a new download.
WATCH = "watch"

WAIT = 60  # Seconds for the library to be free


class ReviewSession(ImportSession):
    def __init__(self, lib, job):
        self.folders = discs(Path(job["source"]))
        super().__init__(lib, None, [os.fsencode(folder) for folder in self.folders])
        self.job = job  # The observer reports to this attempt.
        self.reviewed = folders(job)  # Before the observer updates them
        self.joined = False
        self.operation = job["request"]["operation"]
        self.decision = DECISIONS.get(self.operation)
        self.release = job["request"]["release"]
        self.provider = job["request"].get("provider")
        if self.operation == "accept":
            self.agreed = shown(reviewed(job, self.release, self.provider))
        self.existing = job["request"].get("existing")
        # Beets reads the tags after this. Nobody will look at an automatic import.
        self.automatic = job["auto_import"] and (
            self.operation == WATCH or job["retries"]
        )
        self.found = content(self.folders) if self.automatic else None
        self.reason = None
        self.broken = None  # The album to compare this download with
        self.imported = None

    def choose_match(self, task):
        if os.fsdecode(task.paths[0]) != self.job["source"]:
            return Action.SKIP  # Another album in a subdirectory
        if self.operation in ("retry", WATCH):
            # Even a strong match waits for the user, unless the watcher would
            # have imported it had the provider answered.
            if self.release:
                # Another provider can mistake the ID for one of its own.
                task.candidates = [
                    match
                    for match in task.candidates
                    if self.provider in (None, match.info.data_source)
                ]
                self.reason = "release_missing"
                if task.candidates:
                    self.reason = "release_loaded"
                    info = task.candidates[0].info  # It was asked for by link.
                    self.release, self.provider = release_id(info), info.data_source
                return Action.SKIP
            self.reason = "no_match"
            if task.candidates:
                strong = task.rec == Recommendation.strong
                self.reason = "strong_match" if strong else "weak"
                best = task.candidates[0]
                if strong and self.automatic and release_id(best.info):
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
            found = release_id(match.info), match.info.data_source
            if found == (self.release, self.provider):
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
            for path in library.others(lib, album.id)
        }
        for item in task.imported_items():
            if os.path.realpath(Path(os.fsdecode(item.destination())).parent) in taken:
                album.remove(delete=False)
                emit(self.job, "duplicate", "same_folder")
                raise ImportAbortError


def run(lib, key):
    """Handle one queued request. Runs in its own process, holding the lock."""
    fcntl.flock(int(os.environ["BEETS_UI_LOCK_FD"]), fcntl.LOCK_EX | fcntl.LOCK_NB)
    # SQLite does not queue a writer. While the UI reads one album after another,
    # it can take longer than the 5 seconds that Beets waits.
    lib.timeout = WAIT  # For the threads of an import
    lib._connection().execute(f"PRAGMA busy_timeout = {WAIT * 1000}")
    if key.startswith(removal.PREFIX):
        return removal.run(lib, key, {f for job in attempts() for f in covers(job)})
    if key.startswith(tasks.COVER):
        return repair.cover(lib, key)
    if key.startswith(tasks.REFRESH):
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
    provider = job["request"].get("provider") or job.get("provider")
    count = job["tracks"]
    if release:
        count = len(reviewed(job, release, provider)["mapping"])
    if len(items) == count and all(intact(lib, item, expected) for item in items):
        reason = None if "receipt" in job else "recovered"
        release = release or album.mb_albumid or None
        fields = {"album_id": album.id, "release_id": release, "duplicates": []}
        fields["stored"] = job.get("stored") or stored(album)
        emit(job, "imported", reason, **fields)
    else:
        emit(job, "failed", "partial_import", duplicates=[album.id])
