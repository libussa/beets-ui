"""Invented records. Never reads or populates the user's database or feed."""

import unicodedata
from datetime import UTC, datetime, timedelta
from uuid import UUID

from .state import (
    Album,
    AsIs,
    Candidate,
    Decision,
    Job,
    Removal,
    RemovalStep,
    Request,
    Snapshot,
    Step,
    Tags,
    Track,
)

RECORDS = [
    ("Mira Vale", "Soft Geometry"),
    ("North Arcade", "Parallel Lines"),
    ("Léo Marin", "Feu de nuit"),
    ("Static Bloom", "Tidal Memory"),
    ("Asha Reed", "Slow Current"),
    ("Glass Meridian", "Night Transit"),
    ("Fallow Field", "Orchard Songs"),
    ("Rosa Echo", "Overland"),
    ("Jun Park", "Paper Moon"),
    ("Coast Signal", "Summer Haze"),
    ("Velour Index", "Radiant"),
    ("Tomas Gray", "Cobalt"),
    ("Nina Hayes", "Half Light"),
    ("Milo West", "Small Hours"),
    ("Echo Civic", "Stations"),
]


TITLES = [
    "Threshold",
    "Contour",
    "Plain Air",
    "Second Shape",
    "Lantern",
    "Undertow",
    "Folding",
    "Interval",
    "Glasshouse",
    "Afterimage",
    "Outline",
    "Quiet Angle",
    "Return",
]


def tracks(files, total, changed=(), disc=13):
    """Pair files with a release in order. Leftovers are missing or extra."""
    source = [
        {"file": f"{n:02} {t}.flac", "title": t, "length": 171 + n * 17 % 90}
        for n, t in enumerate(TITLES[:files], 1)
    ]
    release = [
        {
            "index": n,
            "medium": 1 + (n - 1) // disc,
            "medium_index": 1 + (n - 1) % disc,
            "target": t,
            "target_length": 172 + n * 17 % 90,
        }
        for n, t in enumerate(TITLES[:total], 1)
    ]
    for n in changed:
        release[n - 1]["target"] += " (Extended Version)"
        release[n - 1]["target_length"] += 48
    return {
        "tracks": total,
        "mapping": [
            Track(
                **s,
                **r,
                penalties=["track_length", "track_title"]
                if r["index"] in changed
                else [],
            )
            for s, r in zip(source, release)
        ],
        "missing": [Track(**r) for r in release[files:]],
        "extra": [Track(**s) for s in source[total:]],
    }


def metadata(i):
    artist, title = RECORDS[i - 1]
    return {
        "artist": artist,
        "title": title,
        "year": 2025 - i % 6,
        "format": "MP3" if i in (4, 9) else "FLAC",
        "tracks": 9 + i % 5,
        "artwork": f"/demo/{i}.svg",
    }


def request(jobs, operation, key, release, existing):
    job = next(job for job in jobs if job.id == key)
    attempt = job.model_copy(
        update={
            "id": f"requested-{len(jobs)}",
            "release_id": release,
            "request": Request(existing=existing),
            "decision": {"accept": "manual", "as-is": "as-is"}.get(operation),
            "whole": True,
            "retries": 0,
            "retry_at": None,
            "album_id": None,
            "history": [Step(at=datetime.now(UTC), status="queued")],
        }
    )
    jobs.append(attempt)
    return attempt


def load(attempt):
    """Pretend that any release fits, apart from its year."""
    attempt.candidates = [
        Candidate(
            artist=attempt.artist,
            title=attempt.title,
            year=attempt.year - 1,
            distance=0.05,
            penalties=[{"name": "year", "weight": 0.05}],
            provider="MusicBrainz",
            release_id=attempt.release_id,
            **tracks(attempt.tracks, attempt.tracks),
        )
    ]
    attempt.release_id = None
    attempt.content = "demo"
    attempt.as_is = AsIs(
        artist=attempt.artist, title=attempt.title, mixed=False, unread=0
    )
    attempt.history.append(
        Step(at=datetime.now(UTC), status="needs_review", reason="release_loaded")
    )


def finish(attempt):
    if not attempt.decision and attempt.release_id:
        load(attempt)
        return
    if not attempt.decision:
        reason = "weak" if attempt.candidates else "no_match"
        attempt.history.append(
            Step(at=datetime.now(UTC), status="needs_review", reason=reason)
        )
        return
    attempt.history.append(Step(at=datetime.now(UTC), status="imported"))
    attempt.album_id = 700
    attempt.duplicates = []


def demo():
    now = datetime.now(UTC).replace(microsecond=0)
    albums = [
        Album(id=700 - i, added=now - timedelta(hours=(i - 7) ** 2), **metadata(i))
        for i in range(8, 16)
    ]
    # An album that a download below is another copy of.
    albums.append(Album(id=487, added=now - timedelta(days=900), **metadata(2)))
    jobs = []

    def add(i, minutes, status, reason=None, **extra):
        data = metadata(i)
        at = now - timedelta(minutes=minutes)
        history = []
        if status != "waiting":
            history.append(Step(at=at - timedelta(seconds=31), status="queued"))
        if status not in ("waiting", "queued", "matching"):
            history.append(Step(at=at - timedelta(seconds=27), status="matching"))
        if status in ("imported", "duplicate"):
            history.append(Step(at=at - timedelta(seconds=13), status="importing"))
        history.append(Step(at=at, status=status, reason=reason))
        if "content" in extra:
            extra["as_is"] = AsIs(
                artist=data["artist"], title=data["title"], mixed=False, unread=0
            )
        jobs.append(
            Job(
                id=f"sample-{len(jobs)}",
                **data,
                source=f"/downloads/{data['artist']} - {data['title']} ({data['year']}) [{data['format']}]",
                history=history,
                origin=reason != "missing_origin",
                decision="automatic" if len(history) > 1 else None,
                downloaded=at - timedelta(minutes=6),
                **extra,
            )
        )

    def match(i, distance, penalties, **edition):
        if isinstance(penalties, dict):
            penalties = [{"name": n, "weight": w} for n, w in penalties.items()]
        return Candidate(
            **{**metadata(i), **edition}, distance=distance, penalties=penalties
        )

    add(
        1,
        4,
        "needs_review",
        "weak",
        recommendation="medium",
        content="demo",
        tags=Tags(artist="Mira Vale", title="Soft Geometry", year=2024, country="US"),
        origin_tags=Tags(
            artist="Mira Vale",
            title="Soft Geometry",
            year=2024,
            label="Still Forms",
            catalog="SF-024",
            media="CD",
        ),
        candidates=[
            match(
                1,
                0.163,
                {"tracks": 0.063, "year": 0.06, "country": 0.04},
                year=2023,
                country="GB",
                label="Still Forms",
                catalog="SF-024",
                media="CD",
                provider="MusicBrainz",
                release_id=str(UUID(int=1)),
                **tracks(10, 10, changed=[4]),
            ),
            match(
                1,
                0.202,
                {"missing_tracks": 0.122, "album": 0.08},
                title="Soft Geometry (Deluxe)",
                country="US",
                label="Still Forms",
                catalog="SF-024D",
                media="CD",
                edition="deluxe edition",
                provider="MusicBrainz",
                release_id=str(UUID(int=2)),
                **tracks(10, 13, disc=10),
            ),
            match(
                1,
                0.284,
                {
                    "year": 0.11,
                    "tracks": 0.09,
                    "catalognum": 0.054,
                    "missing_tracks": 0.03,
                },
                year=2025,
                country="JP",
                label="Wave Room",
                catalog="WR-106",
                media="CD",
                provider="Discogs",
                url="https://www.discogs.com/",
                **tracks(10, 11, changed=[2, 7]),
            ),
        ],
    )
    add(
        2,
        15,
        "duplicate",
        "duplicate",
        recommendation="strong",
        duplicates=[487],
        content="demo",
        release_id=str(UUID(int=4)),
        origin_tags=Tags(label="Harbour", catalog="HB-12", media="WEB", year=2023),
        candidates=[
            match(
                2,
                0.032,
                ["tracks"],
                provider="MusicBrainz",
                release_id=str(UUID(int=4)),
                **tracks(11, 11),
            )
        ],
    )
    add(3, 29, "needs_review", "no_match", recommendation="none", content="demo")
    add(
        4,
        36,
        "failed",
        "provider_failure",
        retries=1,
        retry_at=now + timedelta(minutes=24),
        auto_import=True,
    )
    add(5, 54, "needs_review", "missing_origin")
    add(
        6,
        89,
        "needs_review",
        "weak",
        recommendation="low",
        content="demo",
        tags=Tags(artist="Glass Meridian", title="Night Transit", year=2025),
        candidates=[
            match(
                6,
                0.38,
                {"unmatched_tracks": 0.21, "album": 0.17},
                title="Night Transit EP",
                provider="MusicBrainz",
                release_id=str(UUID(int=3)),
                **tracks(10, 5),
            )
        ],
    )
    add(7, 150, "needs_review", "historical_skip", whole=False)
    for i, album in enumerate(albums[:-1], 8):
        add(
            i,
            (i - 7) ** 2 * 60,
            "imported",
            recommendation="strong",
            album_id=album.id,
            release_id=str(UUID(int=i)),
            tags=Tags(artist=album.artist, title=album.title.upper(), media="CD"),
            stored=Tags(
                artist=album.artist,
                title=album.title,
                year=album.year,
                country="FR",
                label="Sample Editions",
                catalog=f"SE-{album.id:03}",
                media="CD",
            ),
            candidates=[
                match(
                    i,
                    0.045,
                    ["tracks"],
                    provider="MusicBrainz",
                    release_id=str(UUID(int=i)),
                    **tracks(album.tracks, album.tracks, changed=[2]),
                )
            ],
        )
    for i, status in enumerate(
        ("matching", "queued", "waiting", "importing", "needs_review"), 1
    ):
        jobs.append(
            Job(
                id=f"active-{i}",
                source=f"/downloads/active-{i}",
                artist=[
                    "Sun Atlas",
                    "Kira Grey",
                    "Cedar Line",
                    "Twin Parks",
                    "City Bird",
                ][i - 1],
                title=[
                    "Eastbound",
                    "Solstice",
                    "Evening News",
                    "Hourglass",
                    "Metric Sea",
                ][i - 1],
                artwork=f"/demo/{8 + i}.svg",
                format="FLAC",
                tracks=7 + i,
                origin=status != "waiting",
                history=[
                    Step(
                        at=now - timedelta(minutes=i if i < 5 else 178),
                        status=status,
                        reason={
                            "waiting": "missing_origin",
                            "needs_review": "missed",
                        }.get(status),
                    )
                ],
            )
        )
    ignored = jobs[-1]
    return (
        jobs,
        Snapshot(at=now, albums=albums),
        {ignored.source: Decision(choice="ignored", job=ignored.id)},
    )


def browse(albums, q, format, sort, offset, limit):
    def plain(text):
        text = unicodedata.normalize("NFD", text.lower())
        return "".join(c for c in text if not unicodedata.combining(c))

    def matches(album):
        text = [album.artist, album.title, str(album.year), *TITLES[: album.tracks]]
        return all(word in plain(" ".join(text)) for word in plain(q).split())

    found = [a for a in albums if matches(a) and format in ("", a.format)]
    keys = {
        "added": lambda a: (-a.added.timestamp(), -a.id),
        "artist": lambda a: (plain(a.artist), a.year),
        "year": lambda a: (-a.year, plain(a.artist)),
    }
    return {
        "albums": sorted(found, key=keys[sort])[offset : offset + limit],
        "total": len(found),
        "formats": sorted({a.format for a in albums}),
    }


def audio(album, bitrate, samplerate, bitdepth):
    return [
        {
            "file": f"{n:02} {title}.flac",
            "size": bitrate // 8 * (171 + n * 17 % 90),
            "disc": 1,
            "track": n,
            "title": title,
            "artist": album.artist,
            "length": 171 + n * 17 % 90,
            "format": album.format,
            "bitrate": bitrate,
            "samplerate": samplerate,
            "bitdepth": bitdepth,
        }
        for n, title in enumerate(TITLES[: album.tracks], 1)
    ]


def files(jobs, key):
    """A download that differs from the album in the library."""
    items = audio(next(job for job in jobs if job.id == key), 2_790_000, 96_000, 24)
    items[3] |= {"title": "Second Shape (Alternate Take)", "length": 251}
    size = sum(item["size"] for item in items)
    return {"items": items, "size": size, "unread": []}


def repaired(jobs, album, kind):
    at = datetime.now(UTC)
    if kind == "cover":
        return {"status": "not_found", "at": at}
    source = next(job for job in jobs if job.album_id == album)
    fields = {
        "id": f"found-{len(jobs)}",
        "duplicates": [album],
        "album_id": None,
        "content": "demo",
        "decision": None,
        "history": [Step(at=at, status="duplicate", reason="download_found")],
    }
    jobs.append(source.model_copy(update=fields))
    return {"status": "done", "at": at, "attempt": fields["id"]}


def refreshed(snapshot, key):
    """A release whose provider corrected the year and two titles."""
    album = next(a for a in snapshot.albums if a.id == key)
    every = list(range(album.tracks))

    def change(field, old, value, tracks, file=None):
        return {
            "field": field,
            "library": old,
            "value": value,
            "file": file or old,
            "written": True,
            "tracks": tracks,
        }

    year = str(album.year)
    changes = [
        change("year", year, str(album.year + 1), every),
        change("label", "Sample Editions", "Sample Editions Ltd", every),
        change("title", TITLES[0], TITLES[0] + " (Intro)", [0]),
        change("title", TITLES[1], TITLES[1] + ", Pt. 1", [1]),
        change("comments", None, None, [2], "Ripped by hand"),
        change("mb_workid", None, f"{key:08x}-0000-4000-8000-000000000000", [0]),
    ]
    return {
        "id": f"{key:032x}",
        "status": "ready",
        "at": datetime.now(UTC),
        "tracks": [
            {"disc": 1, "track": n, "title": title}
            for n, title in enumerate(TITLES[: album.tracks], 1)
        ],
        "unmatched": [],
        "changes": changes,
    }


def details(albums, key):
    album = next((a for a in albums if a.id == key), None)
    if not album:
        return None
    items = audio(album, 912_000, 44_100, 16)
    first = key == albums[0].id
    if first:  # As the library check says
        items[3]["size"] = None
    return {
        **album.model_dump(),
        "release_id": album.release_id or str(UUID(int=key)),
        "label": "Sample Editions",
        "catalog": f"SE-{key:03}",
        "country": "FR",
        "media": "CD",
        "edition": None,
        "discogs_id": None,
        "folders": [f"/music/{album.artist}/{album.year} {album.title}"],
        "size": sum(item["size"] or 0 for item in items),
        "items": items,
        "missing": None,
        "covered": not first,
        "revision": f"{key:064x}",
        "incremental": True,
    }


def scan(albums):
    def finding(album, missing=None, gone=(), art=None):
        notes = missing and {"count": missing[0], "notes": [missing[1]]}
        found = {"missing": notes, "gone": list(gone), "art": art}
        return album.model_dump() | found

    findings = [
        finding(albums[0], gone=["04 Second Shape.flac"]),
        finding(albums[2], missing=(3, "track 9, 11–12")),
        finding(albums[4], missing=(1, "disc 2 track 5"), art="gone"),
        finding(albums[5], art="none"),
    ]
    return {
        "at": datetime.now(UTC),
        "seconds": 2.0,
        "albums": len(albums),
        "tracks": sum(album.tracks for album in albums),
        "findings": findings,
        "duplicates": [
            {"reason": reason, "albums": [album.model_dump() | extra for album in pair]}
            for reason, pair, extra in (
                ("name", albums[2:4], {"edition": None}),
                ("edition", albums[4:6], {"edition": "Deluxe Edition"}),
            )
        ],
        "loose": [],
        "unknown": 1,
        "folders": [
            {
                "folder": "Coast Signal/2023 Summer Haze",
                "audio": 1,
                "files": 1,
                "size": 31_400_000,
                "names": ["03 Plain Air.1.flac"],
            },
            {
                "folder": "Old Rips/Unsorted",
                "audio": 7,
                "files": 9,
                "size": 214_000_000,
                "names": [f"{n:02}.mp3" for n in range(1, 6)],
            },
        ],
        "more": 0,
        "beside": 41,
        "unreadable": 0,
    }


def delete(albums, key):
    found = details(albums, key)
    return found and Removal(
        **found | {"id": f"delete-{key}", "album_id": key},
        history=[RemovalStep(at=datetime.now(UTC), status="queued")],
    )


def deleted(albums, removal):
    albums[:] = [album for album in albums if album.id != removal.album_id]
    removal.left = [removal.folders[0] + "/rip.log"]
    removal.history.append(RemovalStep(at=datetime.now(UTC), status="deleted"))
