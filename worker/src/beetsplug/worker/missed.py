"""Find downloads that Beets never took, for example while it was stopped.

They only become reports to match and review. Nothing here imports.
"""

import os
import time
from pathlib import Path
from uuid import uuid4

from beets.importer.state import ImportState
from beets.importer.tasks import albums_in_dir
from beets.library import Item, ReadError
from beetsplug.inbox import AUDIO, emit, lookalikes, roots, source_data


def changed(paths):
    """When these last changed here. A download can keep older file times."""
    stats = [path.stat() for path in paths]
    return max(max(stat.st_mtime, stat.st_ctime) for stat in stats)


def imported():
    """Folders that Beets recorded as done, when `incremental` is on."""
    history = ImportState(readonly=True).taghistory
    return {os.fsdecode(path) for paths in history for path in paths}


def albums(downloads):
    """The albums in the download folders. Loose files in one are no album."""
    for root in downloads:
        for folders, audio in within(root):
            if folders[0] != Path(root):
                yield folders, audio


def within(*roots):
    """Every folder with audio, and its audio files. Links could point anywhere."""
    for root in roots:
        for found, files in albums_in_dir(os.fsencode(root)):
            folders = [Path(os.fsdecode(path)) for path in found]
            audio = [Path(os.fsdecode(path)) for path in files]
            audio = [path for path in audio if path.suffix.lower() in AUDIO]
            linked = any(path.is_symlink() for path in folders + audio)
            if audio and not linked:
                yield folders, audio


def reported(folders, audio, known):
    """Whether an album is known as a whole. A disc can land after the others."""
    found = [folder for folder in folders if str(folder) in known]
    return bool(found) and all(
        any(path.is_relative_to(folder) for folder in found) for path in audio
    )


def find(downloads, known, age):
    """Albums that are not known and have been still for a while."""
    for folders, audio in albums(downloads):
        if reported(folders, audio, known):
            continue
        try:
            if time.time() - changed(folders + audio) >= age:
                yield folders, audio
        except OSError:
            continue  # Still being moved


def read_all(paths):
    items = []
    for path in paths:
        try:
            items.append(Item.from_path(os.fsencode(path)))
        except ReadError:
            continue
    return items


def describe(library, folders, audio):
    """A report that asks for a match, or None if Beets cannot read the files."""
    items = read_all(audio)
    if not items:
        return None
    job = {"id": uuid4().hex, "source": str(folders[0]), "history": []}
    job.update(source_data(roots(folders), items))
    job["covers"] = [str(folder) for folder in folders]
    job["duplicates"] = lookalikes(library, job, items[0])
    return job


def report(job):
    emit(job, "needs_review", "possible_match" if job["duplicates"] else "missed")
