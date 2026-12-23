"""Album-only bench command for Beets 2.15.0. One flat album per source."""

import hashlib
import json
import os
from pathlib import Path
from uuid import UUID

from beets import config, plugins, ui
from beets.autotag.match import Recommendation
from beets.importer import Action, DuplicateAction, ImportSession
from requests import RequestException

ROOT = Path("/downloads")
EVENTS = Path("/config/events.jsonl")


def fingerprint(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not path.is_file():
            raise ui.UserError("Expected one flat album with regular files")
        digest.update(os.fsencode(path.name) + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def candidate(match):
    return {
        "release": match.info.album_id,
        "artist": match.info.artist,
        "album": match.info.album,
        "distance": float(match.distance),
        "penalties": dict(match.distance.items()),
        "mapping": [
            {
                "file": os.fsdecode(os.path.basename(item.path)),
                "title": item.title,
                "target": track.title,
                "index": track.index,
                "recording": track.track_id,
                "penalties": dict(match.distance.tracks[track].items()),
            }
            for item, track in match.mapping.items()
        ],
        "extra_files": [os.fsdecode(os.path.basename(i.path)) for i in match.extra_items],
        "missing_tracks": [t.index for t in match.extra_tracks],
    }


class ReviewSession(ImportSession):
    def __init__(self, lib, folder, release):
        super().__init__(lib, None, [os.fsencode(folder)])
        self.source = folder.name
        self.digest = fingerprint(folder)
        self.release = release
        self.started = False
        self.status = None

    def emit(self, event, **data):
        with EVENTS.open("a") as out:
            print(
                json.dumps(dict(source=self.source, fingerprint=self.digest, event=event, **data)),
                file=out,
            )

    def choose_match(self, task):
        self.status = "apply"
        if self.release:
            for match in task.candidates:
                if match.info.identifier == ("MusicBrainz", self.release):
                    return match
            self.status = "release_missing"
        elif not task.candidates:
            self.status = "no_match"
        elif task.rec == Recommendation.strong:
            return task.candidates[0]
        else:
            self.status = "weak"
        return Action.SKIP

    def get_duplicate_action(self, task, found_duplicates):
        self.emit(
            "duplicate",
            albums=[a.id for a in found_duplicates],
            policy=super().get_duplicate_action(task, found_duplicates).name,
        )
        return DuplicateAction.SKIP


class ReviewPlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("import_task_start", self.start)
        self.register_listener("import_task_choice", self.choice)
        self.register_listener("album_imported", self.imported)
        self.current = None

    def start(self, session, task):
        if isinstance(session, ReviewSession):
            session.started = True
            session.emit("import_task_start", requested=session.release)

    def choice(self, session, task):
        if isinstance(session, ReviewSession):
            session.emit(
                "import_task_choice",
                action=task.choice_flag.name,
                reason=session.status,
                recommendation=task.rec.name,
                candidates=[candidate(c) for c in task.candidates],
            )

    def imported(self, album):
        if self.current:
            self.current.emit("album_imported", album_id=album.id, release=album.mb_albumid)

    def commands(self):
        cmd = ui.Subcommand("review", help="Run the isolated album import proof")
        cmd.parser.add_option("--accept")
        cmd.parser.add_option("--fingerprint")
        cmd.func = self.run
        return [cmd]

    def run(self, lib, opts, args):
        if (
            not args
            or bool(opts.accept) != bool(opts.fingerprint)
            or (opts.accept and len(args) != 1)
        ):
            raise ui.UserError(
                "Use review SOURCE ... or review --accept UUID --fingerprint HASH SOURCE"
            )
        release = str(UUID(opts.accept)) if opts.accept else None
        config["threaded"] = False
        config["raise_on_error"] = True  # Otherwise a failed search looks like an empty one.
        config["import"].set_args(
            {
                "autotag": True,
                "quiet": True,
                "resume": False,
                "incremental": True,
                "incremental_skip_later": True,
                "search_ids": [release] if release else [],
            }
        )
        for name in args:
            folder = ROOT / name
            if (
                name != folder.name
                or folder.is_symlink()
                or folder.resolve().parent != ROOT
                or not folder.is_dir()
            ):
                raise ui.UserError("Expected a source directory name under /downloads")
            session = ReviewSession(lib, folder, release)
            if release and session.digest != opts.fingerprint:
                session.emit("source_changed")
                continue
            self.current = session
            try:
                session.run()
                if not session.started:
                    session.emit("no_task")
            except (RequestException, ConnectionError) as error:
                if not session.started or session.status is not None:
                    raise  # An error after selection could follow library writes.
                session.emit("provider_failure", error=type(error).__name__)
            finally:
                self.current = None
        plugins.send("import", lib=lib, paths=[os.fsencode(ROOT / n) for n in args])
