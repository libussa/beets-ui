"""One retained record per album task. A choice is never a receipt."""

import sqlite3
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    FiniteFloat,
    PositiveInt,
    field_validator,
    model_validator,
)

Status = Literal[
    "waiting",
    "queued",
    "matching",
    "importing",
    "needs_review",
    "duplicate",
    "failed",
    "imported",
]
ATTENTION = ("needs_review", "duplicate", "failed")


class Metadata(BaseModel):
    artist: str = ""
    title: str = ""
    year: int | None = None
    tracks: int | None = None
    format: str | None = None
    artwork: str | None = Field(
        default=None, pattern=r"^(/api/art/[a-f0-9]{64}\.(jpg|png)|/demo/\d+\.svg)$"
    )


class Album(Metadata):
    id: PositiveInt
    added: AwareDatetime
    release_id: str | None = None


class Tags(BaseModel):
    artist: str | None = None
    title: str | None = None
    year: int | None = None
    country: str | None = None
    label: str | None = None
    catalog: str | None = None
    media: str | None = None
    edition: str | None = None


class Penalty(BaseModel):
    name: str
    weight: FiniteFloat | None = None


class Track(BaseModel):
    """A source file, a release track, or both when Beets paired them."""

    file: str | None = None
    title: str | None = None
    length: FiniteFloat | None = None
    target: str | None = None
    target_length: FiniteFloat | None = None
    index: int | None = None
    medium: int | None = None
    medium_index: int | None = None
    penalties: list[str] = []


class Candidate(Tags):
    artist: str = ""
    title: str = ""
    release_id: str | None = None
    provider: str | None = None
    url: str | None = Field(default=None, pattern=r"^https://")
    distance: FiniteFloat
    tracks: int | None = None
    penalties: list[Penalty] = []
    mapping: list[Track] = []
    # None in reports that predate these fields. An empty list is a finding.
    missing: list[Track] | None = None
    extra: list[Track] | None = None

    @field_validator("penalties", mode="before")
    @classmethod
    def accept_names(cls, value):
        # v0.1 reports listed the names alone.
        return [{"name": p} if isinstance(p, str) else p for p in value]


class Step(BaseModel):
    at: AwareDatetime | None = None
    status: Status
    reason: str | None = None


class AsIs(BaseModel):
    """The album Beets would store from the tags on disk."""

    artist: str
    title: str
    mixed: bool  # Tracks name different albums
    unread: int  # Audio files Beets could not read


class Hold(BaseModel):
    until: AwareDatetime | None = None


class Existing(BaseModel):
    """An album to replace, as it was when the user saw it."""

    album: PositiveInt
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class Request(BaseModel):
    existing: Literal["keep"] | Existing | None = None


class Job(Metadata):
    id: str
    source: str
    # All folders of the album, when its discs are beside each other.
    folders: list[str] = []
    # Every folder it read, including those inside an album folder.
    covers: list[str] = []
    fingerprint: str | None = None
    # Hash of the reviewed files. Only the observer sets it, on eligible reviews.
    content: str | None = None
    # Whether the source holds every file of the album. Unknown before matching.
    whole: bool | None = None
    as_is: AsIs | None = None
    origin: bool | None = None
    tags: Tags | None = None
    origin_tags: Tags | None = None
    # The tags an import left in the library. Unknown in older reports.
    stored: Tags | None = None
    downloaded: AwareDatetime | None = None
    recommendation: str | None = None
    candidates: list[Candidate] = []
    release_id: str | None = None
    provider: str | None = None  # Whose ID that is
    unanswered: str | None = None  # The provider that failed during the match
    album_id: PositiveInt | None = None
    duplicates: list[int] = []
    # Automatic lookups in a row so far, and when the worker plans another.
    retries: int = 0
    retry_at: AwareDatetime | None = None
    # Whether that lookup imports a strong match.
    auto_import: bool = False
    # Set by the worker when this service asked it not to retry for now.
    hold: Hold | None = None
    decision: str | None = None
    request: Request | None = None
    # The deletion of the album it replaced.
    removal: str | None = None
    history: list[Step] = Field(min_length=1)

    @model_validator(mode="after")
    def check_receipt(self):
        if (self.history[-1].status == "imported") != bool(self.album_id):
            raise ValueError("An imported job must have an album receipt")
        return self


class RemovalStep(BaseModel):
    at: AwareDatetime
    status: Literal["queued", "deleting", "deleted", "failed"]
    reason: str | None = None


class Removal(Metadata):
    """A request to delete one album, and what became of it."""

    id: str
    album_id: PositiveInt
    size: int
    folders: list[str]
    # Files still there. Beets does not track the ones left by a success.
    left: list[str] = []
    history: list[RemovalStep] = Field(min_length=1)


class Snapshot(BaseModel):
    at: AwareDatetime
    albums: list[Album]
    skips: list[Job] = []


class Decision(BaseModel):
    """Set one source aside. The worker only learns to hold its retries."""

    choice: Literal["ignored", "deferred"]
    until: AwareDatetime | None = None
    job: str
    fingerprint: str | None = None

    def covers(self, row, now):
        if row["status"] not in ATTENTION or (self.until and self.until <= now):
            return False
        # A logged skip keeps its ID when its files change. It loses its
        # fingerprint once they are gone, which needs no new decision.
        if row["id"] == self.job:
            return row["fingerprint"] in (None, self.fingerprint)
        # A later attempt on the same files, unless it left something to clean up.
        return (
            row["fingerprint"] is not None
            and row["fingerprint"] == self.fingerprint
            and row["reason"] not in ("partial_import", "outcome_unknown")
        )


def triage(rows, decisions, now: datetime):
    """Mark the current attempts set aside. They offer no import until restored."""
    results = []
    for row in rows:
        decision = decisions.get(row["source"]) if row["current"] else None
        if decision and decision.covers(row, now):
            aside = decision.model_dump(include={"choice", "until"})
            closed = dict.fromkeys(("acceptable", "comparable", "retryable"), False)
            row = {**row, **closed, "set_aside": aside}
        results.append(row)
    return results


def holds(rows):
    """Where the worker's automatic retries do not match the decisions yet."""
    for row in rows:
        aside = row.get("set_aside")
        hold = aside and {"until": aside["until"]}
        if row["current"] and row["retry_at"] and row["hold"] != hold:
            yield row["id"], hold


def state(jobs, snapshot, errors=0, demo=False, removals=(), paused=False):
    albums = snapshot.albums if snapshot else []
    # Historical skips have no reliable time. They never supersede observed tasks.
    jobs = sorted(
        jobs,
        key=lambda j: (j.history[-1].at.timestamp() if j.history[-1].at else 0, j.id),
        reverse=True,
    )
    deletions = {
        (removal.album_id, removal.history[-1].at)
        for removal in removals
        if removal.history[-1].status == "deleted"
    }
    results = []
    seen = set()
    for job in [*jobs, *(snapshot.skips if snapshot else [])]:
        latest = job.history[-1]
        results.append(
            dict(
                **job.model_dump(),
                status=latest.status,
                reason=latest.reason,
                started=job.history[0].at,
                updated=latest.at,
                current=job.source not in seen,
                acceptable=job.source not in seen
                and latest.status in ("needs_review", "failed")
                and bool(job.content),
                # The user must first say what happens to the album already there.
                comparable=job.source not in seen
                and latest.status == "duplicate"
                and bool(job.content),
                retryable=job.source not in seen
                and (
                    latest.status in ATTENTION
                    # Its album was deleted since. Beets can use the ID again.
                    or any(
                        album == job.album_id and at >= latest.at
                        for album, at in deletions
                    )
                )
                # A logged skip has no time. Its missing source is long gone.
                and not (latest.reason == "source_missing" and not latest.at),
            )
        )
        seen.update(job.covers, job.folders, [job.source])
    return {
        "jobs": results,
        "albums": albums,
        "removals": sorted(
            (
                {**removal.model_dump(), **removal.history[-1].model_dump()}
                for removal in removals
            ),
            key=lambda removal: removal["at"],
            reverse=True,
        ),
        "demo": demo,
        "paused": paused,
        "health": {
            "last_event": jobs[0].history[-1].at if jobs else None,
            "last_snapshot": snapshot.at if snapshot else None,
            "errors": errors,
        },
    }


def remember(decisions, source, decision):
    if decision:
        decisions[source] = decision
    else:
        decisions.pop(source, None)


class Store:
    """Poll atomically published reports. Retain the last good copy across outages."""

    def __init__(self, path: Path, feed: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.feed = feed
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS reports (name TEXT PRIMARY KEY, body BLOB)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS decisions (source TEXT PRIMARY KEY, body TEXT)"
        )
        self.decisions = {
            source: Decision.model_validate_json(body)
            for source, body in self.db.execute("SELECT source, body FROM decisions")
        }
        # Polls and decisions run in threads that share this connection.
        self.lock = Lock()
        self.stamps = {}
        self.errors = None
        self.paused = False

    def decide(self, source, decision):
        with self.lock:
            with self.db:
                self.db.execute("DELETE FROM decisions WHERE source = ?", (source,))
                if decision:
                    self.db.execute(
                        "INSERT INTO decisions VALUES(?, ?)",
                        (source, decision.model_dump_json()),
                    )
            remember(self.decisions, source, decision)

    def poll(self):
        errors = 0
        changes = {}
        try:
            files = list(self.feed.iterdir())
        except OSError:
            files = []
            errors += 1
        with self.lock, self.db:
            for path in files:
                if path.suffix != ".json" or path.is_symlink() or not path.is_file():
                    continue
                try:
                    stat = path.stat()
                    stamp = (stat.st_mtime_ns, stat.st_ino)
                    if self.stamps.get(path.name) == stamp:
                        continue
                    body = path.read_bytes()
                    if path.name == "library.json":
                        Snapshot.model_validate_json(body)
                    elif path.name.startswith("delete-"):
                        if Removal.model_validate_json(body).id != path.stem:
                            raise ValueError
                    elif Job.model_validate_json(body).id != path.stem:
                        raise ValueError
                except ValueError, OSError:
                    errors += 1
                    continue
                self.db.execute(
                    "INSERT OR REPLACE INTO reports VALUES(?, ?)", (path.name, body)
                )
                changes[path.name] = stamp
        # The worker keeps this file while it makes the watcher wait.
        paused = (self.feed / "paused").exists()
        if changes or errors != self.errors or paused != self.paused:
            jobs = []
            removals = []
            snapshot = None
            for name, body in self.db.execute(
                "SELECT name, body FROM reports ORDER BY name"
            ):
                if name == "library.json":
                    snapshot = Snapshot.model_validate_json(body)
                elif name.startswith("delete-"):
                    removals.append(Removal.model_validate_json(body))
                else:
                    jobs.append(Job.model_validate_json(body))
            self.data = state(jobs, snapshot, errors, removals=removals, paused=paused)
            self.stamps.update(changes)
            self.errors = errors
            self.paused = paused
