"""Invented records. Never reads or populates the user's database or feed."""

from datetime import UTC, datetime, timedelta

from .state import Album, Candidate, Job, Snapshot, Step, state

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


def demo():
    now = datetime.now(UTC).replace(microsecond=0)
    albums = [
        Album(id=700 - i, added=now - timedelta(hours=(i - 7) ** 2), **metadata(i))
        for i in range(8, 16)
    ]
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
        jobs.append(
            Job(
                id=f"sample-{len(jobs)}",
                **data,
                source=f"/downloads/{data['artist']} - {data['title']} ({data['year']}) [{data['format']}]",
                history=history,
                origin=reason != "missing_origin",
                decision="automatic" if len(history) > 1 else None,
                **extra,
            )
        )

    def match(i, distance, penalties, **edition):
        return Candidate(
            **{**metadata(i), **edition}, distance=distance, penalties=penalties
        )

    add(
        1,
        4,
        "needs_review",
        "weak",
        recommendation="medium",
        candidates=[
            match(
                1,
                0.163,
                ["year", "country", "tracks"],
                year=2023,
                country="GB",
                label="Still Forms",
                catalog="SF-024",
            ),
            match(
                1,
                0.202,
                ["album", "missing_tracks"],
                title="Soft Geometry (Deluxe)",
                country="US",
                label="Still Forms",
                catalog="SF-024D",
                tracks=13,
            ),
            match(
                1,
                0.284,
                ["year", "tracks", "catalognum"],
                year=2025,
                country="JP",
                label="Wave Room",
                catalog="WR-106",
                tracks=11,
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
        candidates=[match(2, 0.032, ["tracks"])],
    )
    add(3, 29, "needs_review", "no_match", recommendation="none")
    add(4, 36, "failed", "provider_failure")
    add(5, 54, "needs_review", "missing_origin")
    add(
        6,
        89,
        "needs_review",
        "weak",
        recommendation="low",
        candidates=[
            match(6, 0.38, ["album", "tracks"], title="Night Transit EP", tracks=5)
        ],
    )
    add(7, 150, "needs_review", "historical_skip")
    for i, album in enumerate(albums, 8):
        add(
            i,
            (i - 7) ** 2 * 60,
            "imported",
            recommendation="strong",
            album_id=album.id,
            candidates=[match(i, 0.045, ["tracks"])],
        )
    for i, status in enumerate(
        ("matching", "queued", "waiting", "importing", "ignored"), 1
    ):
        jobs.append(
            Job(
                id=f"active-{i}",
                source=f"/downloads/{status}",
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
                        reason={"waiting": "missing_origin", "ignored": "ignored"}.get(
                            status
                        ),
                    )
                ],
            )
        )
    return state(jobs, Snapshot(at=now, albums=albums), demo=True)
