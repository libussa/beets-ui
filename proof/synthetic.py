"""Synthetic regressions. Run in an empty disposable bench (see README)."""

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from uuid import UUID

from bench import run, snapshot
from mutagen.flac import FLAC

config = Path("/config")
downloads = Path("/downloads")
music = Path("/music")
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


def review(*args):
    events = config / "events.jsonl"
    offset = events.stat().st_size if events.exists() else 0
    run("review", *args, proof=True)
    return [json.loads(line) for line in events.read_bytes()[offset:].splitlines()]


def verify(db, event, key):
    assert event["event"] == "album_imported" and event["release"] == key
    rows = db.execute(
        "select path,mb_albumid,mb_trackid from items where album_id=?", (event["album_id"],)
    ).fetchall()
    assert len(rows) == 2 and {r[2] for r in rows} == {first, second}
    for path, album_id, recording in rows:
        tags = FLAC(music / path.decode())
        assert album_id == key == tags["musicbrainz_albumid"][0]
        assert "bench_unknown" not in tags
        source_file = downloads / event["source"] / ("1.flac" if recording == first else "2.flac")
        assert tags.info.md5_signature == FLAC(source_file).info.md5_signature
        assert recording == tags["musicbrainz_trackid"][0]
        assert tags["title"][0] == {first: "Sun", second: "Moon"}[recording]


def main():
    if any(config.iterdir()):
        raise RuntimeError("Expected an empty disposable /config")
    (config / "config.yaml").write_text("""
plugins: musicbrainz scrub
library: /config/test.db
directory: /music
match:
  strong_rec_thresh: 0.14
import:
  copy: yes
  write: yes
""")
    catalog = {
        "search": {
            "Weak": [weak, other],
            "Exact": [strong],
            "Absent": [],
            "Fault": "error",
            "Duplicate": [strong],
        },
        "releases": {weak: release("Cloud"), other: release("Wish"), strong: release("Exact")},
    }
    catalog_path = config / "catalog.json"
    catalog_path.write_text(json.dumps(catalog))
    for name in ("Weak", "Exact", "Absent", "Fault"):
        source(name)
    db = sqlite3.connect(config / "test.db")
    start, choice, _, automatic, success = review("Weak", "Exact")
    assert start["event"] == "import_task_start"
    assert choice["action"] == "SKIP" and choice["reason"] == "weak"
    ranked = choice["candidates"]
    assert {c["release"] for c in ranked} == {weak, other}
    assert ranked[0]["distance"] < ranked[1]["distance"] and ranked[1]["penalties"]
    assert automatic["recommendation"] == "strong" and success["source"] == "Exact"
    verify(db, success, strong)
    assert db.execute("select count(*) from albums").fetchone() == (1,)
    before = snapshot(config / "test.db")
    assert review("Exact")[0]["event"] == "no_task"
    assert snapshot(config / "test.db") == before

    shutil.copytree(downloads / "Exact", downloads / "Duplicate")
    duplicate = review("Duplicate")[-1]
    assert duplicate["event"] == "duplicate" and duplicate["policy"] == "REMOVE"
    assert duplicate["albums"] == [success["album_id"]] and snapshot(config / "test.db") == before

    _, fault, _, absent = review("Fault", "Absent")
    assert fault["event"] == "provider_failure" and absent["reason"] == "no_match"
    args = ["--accept", weak, "--fingerprint", start["fingerprint"], "Weak"]
    run("import", "-q", "--search-id", weak, "/downloads/Weak")
    probe = json.loads((config / "probe.jsonl").read_text().splitlines()[-1])
    assert probe["action"] == "SKIP" and probe["recommendation"] != "strong"
    assert snapshot(config / "test.db") == before
    missing = catalog["releases"].pop(weak)
    catalog_path.write_text(json.dumps(catalog))
    assert review(*args)[-1]["reason"] == "release_missing"
    catalog["releases"][weak] = missing
    catalog_path.write_text(json.dumps(catalog))
    marker = downloads / "Weak/origin.yaml"
    marker.write_text("changed")
    assert review(*args)[0]["event"] == "source_changed" and snapshot(config / "test.db") == before
    marker.unlink()
    _, manual, imported = review(*args)
    assert manual["recommendation"] != "strong" and manual["action"] == "APPLY"
    assert [
        m["file"] for m in sorted(manual["candidates"][0]["mapping"], key=lambda m: m["index"])
    ] == ["1.flac", "2.flac"]
    verify(db, imported, weak)
    print("Synthetic import checks passed")


if __name__ == "__main__":
    main()
