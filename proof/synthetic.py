"""Invented albums, and what a check must not change."""

import hashlib
import sqlite3
import subprocess
from pathlib import Path
from uuid import UUID

downloads = Path("/downloads")
weak, other, strong, first, second = [str(UUID(int=n)) for n in range(1, 6)]


def source(name):
    folder = downloads / name
    folder.mkdir()
    for n, title in enumerate(("Sun", "Moon"), 1):
        subprocess.run(
            [
                "flac",
                "-s",
                "--force-raw-format",
                "--endian=little",
                "--sign=signed",
                "--channels=1",
                "--bps=16",
                "--sample-rate=8000",
                "-T",
                "artist=Artist",
                "-T",
                "BENCH_UNKNOWN=strip",
                "-T",
                "album=" + name,
                "-T",
                "title=" + title,
                "-T",
                f"tracknumber={n}",
                "-o",
                folder / f"{n}.flac",
                "-",
            ],
            input=bytes([n, 0]) * 8000,
            check=True,
        )


def release(album):
    return {
        "artist": "Artist",
        "album": album,
        "tracks": [
            {
                "title": title,
                "track_id": track_id,
                "index": n,
                "medium_index": n,
                "medium": 1,
                "medium_total": 2,
                "length": 1,
            }
            for n, (title, track_id) in enumerate([("Sun", first), ("Moon", second)], 1)
        ],
    }


def snapshot(library, music=Path("/music")):
    with sqlite3.connect(f"file:{library}?mode=ro", uri=True) as db:
        rows = list(db.iterdump())
    return rows, file_hashes(music)


def file_hashes(music):
    hashes = {}
    for path in music.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(music)] = hashlib.file_digest(
                    stream, "sha256"
                ).digest()
    return hashes
