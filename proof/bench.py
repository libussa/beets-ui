"""Run inside the offline image with writable copies of config and music."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml


def run(*args, proof=False):
    settings = yaml.safe_load(Path("/config/config.yaml").read_text())
    names = settings["plugins"].split() + ["offline"]
    if proof:
        names.append("review")
    override = {
        "pluginpath": ["/proof"],
        "plugins": names,
        "threaded": False,
        "lastgenre": {"auto": False},
        "import": {"duplicate_action": "remove" if proof else "skip"},
    }
    Path("/config/override.yaml").write_text(yaml.safe_dump(override))
    with Path("/config/output.log").open("a") as out:
        subprocess.run(
            ["beet", "-c", "/config/override.yaml", *args], stdout=out, stderr=out, check=True
        )


def snapshot(library=Path("/config/musiclibrary.blb"), music=Path("/music")):
    with sqlite3.connect(f"file:{library}?mode=ro", uri=True) as db:
        rows = list(db.iterdump())
    return rows, file_hashes(music)


def file_hashes(music):
    hashes = {}
    for path in music.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(music)] = hashlib.file_digest(stream, "sha256").digest()
    return hashes


def replay():
    fixtures = json.loads(Path("/fixtures.json").read_text())
    catalog = {
        "search": {f["source"]: [f["release"]] for f in fixtures},
        "releases": json.loads(Path("/releases.json").read_text()),
    }
    Path("/config/catalog.json").write_text(json.dumps(catalog))
    [duplicate] = [f["source"] for f in fixtures if f["seeded"]]
    names = [f["source"] for f in fixtures if not f["seeded"]]
    if sys.argv[1] == "baseline":
        run("import", "-q", *["/downloads/" + name for name in [duplicate, *names]])
    else:
        with sqlite3.connect("file:/config/musiclibrary.blb?mode=ro", uri=True) as db:
            [(seed_id,)] = db.execute("SELECT id FROM albums")
        before = snapshot()
        run("review", duplicate, proof=True)
        assert before == snapshot(), "duplicate changed library rows or files"
        run("review", *names, proof=True)
        events = [
            json.loads(line) for line in Path("/config/events.jsonl").read_text().splitlines()
        ]
        dup = events[2]
        assert dup["event"] == "duplicate" and dup["albums"] == [seed_id] and dup["policy"] == "REMOVE"
        results = {e["source"]: e for e in events if e["event"] == "album_imported"}
        assert set(results) == set(names)
        with sqlite3.connect("file:/config/musiclibrary.blb?mode=ro", uri=True) as db:
            for fixture in fixtures:
                if fixture["seeded"]:
                    continue
                event = results[fixture["source"]]
                assert event["release"] == fixture["release"]
                tracks = db.execute(
                    "select mb_albumid from items where album_id=?", (event["album_id"],)
                ).fetchall()
                assert tracks == [(event["release"],)] * fixture["tracks"]
        probes = Path("/config/probe.jsonl").read_text()
        assert probes == Path("/baseline/config/probe.jsonl").read_text()
        for line in probes.splitlines():
            record = json.loads(line)
            assert record["origin"]["album"].lower() == record["filters"]["release"]
            assert record["origin"]["year"] == record["filters"]["date"]
            print(record["recommendation"], record["distances"], sorted(record["filters"]))
        assert file_hashes(Path("/baseline/music")) == file_hashes(Path("/music"))
        print("Private replay passed")


if __name__ == "__main__":
    replay()
