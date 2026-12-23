"""One retained record per album task. A choice is never a receipt."""

import sqlite3
from pathlib import Path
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
    "ignored",
]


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


class Job(Metadata):
    id: str
    source: str
    fingerprint: str | None = None
    # Hash of the reviewed files. Only the observer sets it, on eligible reviews.
    content: str | None = None
    # Whether the source holds every file of the album. Unknown before matching.
    whole: bool | None = None
    origin: bool | None = None
    tags: Tags | None = None
    origin_tags: Tags | None = None
    recommendation: str | None = None
    candidates: list[Candidate] = []
    release_id: str | None = None
    album_id: PositiveInt | None = None
    duplicates: list[int] = []
    decision: str | None = None
    history: list[Step] = Field(min_length=1)

    @model_validator(mode="after")
    def check_receipt(self):
        if (self.history[-1].status == "imported") != bool(self.album_id):
            raise ValueError("An imported job must have an album receipt")
        return self


class Snapshot(BaseModel):
    at: AwareDatetime
    albums: list[Album]
    skips: list[Job] = []


def state(jobs, snapshot, errors=0, demo=False):
    albums = snapshot.albums if snapshot else []
    # Historical skips have no reliable time. They never supersede observed tasks.
    jobs = sorted(
        jobs,
        key=lambda j: (j.history[-1].at.timestamp() if j.history[-1].at else 0, j.id),
        reverse=True,
    )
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
                retryable=job.source not in seen
                and latest.status in ("needs_review", "failed", "duplicate")
                # A logged skip has no time. Its missing source is long gone.
                and not (latest.reason == "source_missing" and not latest.at)
                and (not job.fingerprint if job.whole is None else job.whole),
            )
        )
        seen.add(job.source)
    return {
        "jobs": results,
        "albums": albums,
        "demo": demo,
        "health": {
            "last_event": jobs[0].history[-1].at if jobs else None,
            "last_snapshot": snapshot.at if snapshot else None,
            "errors": errors,
        },
    }


class Store:
    """Poll atomically published reports. Retain the last good copy across outages."""

    def __init__(self, path: Path, feed: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.feed = feed
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS reports (name TEXT PRIMARY KEY, body BLOB)"
        )
        self.stamps = {}
        self.errors = None

    def poll(self):
        errors = 0
        changes = {}
        try:
            files = list(self.feed.iterdir())
        except OSError:
            files = []
            errors += 1
        with self.db:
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
                    elif Job.model_validate_json(body).id != path.stem:
                        raise ValueError
                except (ValueError, OSError):
                    errors += 1
                    continue
                self.db.execute(
                    "INSERT OR REPLACE INTO reports VALUES(?, ?)", (path.name, body)
                )
                changes[path.name] = stamp
        if changes or errors != self.errors:
            jobs = []
            snapshot = None
            for name, body in self.db.execute(
                "SELECT name, body FROM reports ORDER BY name"
            ):
                if name == "library.json":
                    snapshot = Snapshot.model_validate_json(body)
                else:
                    jobs.append(Job.model_validate_json(body))
            self.data = state(jobs, snapshot, errors)
            self.stamps.update(changes)
            self.errors = errors
