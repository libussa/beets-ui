"""Integration check inside the isolated proof image, using synthetic data only."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from synthetic import other, release, source, strong, weak

config = Path("/config")
assert not any(config.iterdir())
(config / "config.yaml").write_text("""
pluginpath: [/proof,/observer,/config/plugins]
plugins: musicbrainz rewrite vinyl offline inbox
musicbrainz: {data_source_mismatch_penalty: 0}
library: /config/test.db
directory: /music
threaded: no
import:
  copy: yes
  duplicate_action: skip
""")
longer = release("Wish")
longer["tracks"].append(
    {
        "title": "Star",
        "track_id": "star",
        "index": 3,
        "medium": 2,
        "medium_index": 1,
        "length": 9,
    }
)
(config / "catalog.json").write_text(
    json.dumps(
        {
            "search": {
                "Weak": [weak, other],
                "Exact": [strong],
                "Duplicate": [strong],
                "Absent": [],
                "Outage": "error",
                "Partial": "error",
                "Silent": [],
            },
            "releases": {
                weak: release("Cloud"),
                other: longer,
                strong: release("Exact"),
            },
        }
    )
)
# Loaded before the observer, like an origin plugin that corrects search tags.
(config / "plugins").mkdir()
(config / "plugins/rewrite.py").write_text("""
from beets.plugins import BeetsPlugin
class Rewrite(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("import_task_start", self.start)
    def start(self, session, task):
        for item in task.items:
            item.label = "Rewritten"
""")
# Another provider that still answers when MusicBrainz does not.
(config / "plugins/vinyl.py").write_text("""
from beets.autotag import AlbumInfo, TrackInfo
from beets.metadata_plugins import MetadataSourcePlugin
class VinylPlugin(MetadataSourcePlugin):
    data_source = "Vinyl"
    def candidates(self, items, artist, album, va_likely):
        if album == "Silent":
            raise RuntimeError("controlled provider outage")
        if album == "Partial":
            tracks = [TrackInfo(title="Side", track_id="a", index=1, length=1)]
            yield AlbumInfo(
                tracks, album=album, artist="Other", album_id="1", data_source="Vinyl"
            )
    def item_candidates(self, item, artist, title):
        return []
    def album_for_id(self, album_id):
        return None
    def track_for_id(self, track_id):
        return None
""")
for name in ("Weak", "Exact", "Absent", "Outage", "Partial", "Silent"):
    source(name)
os.utime("/downloads/Exact/1.flac", (0, 2_000_000_000))
# Three files. One candidate has two tracks, the other has three.
shutil.copy("/downloads/Weak/2.flac", "/downloads/Weak/3.flac")
Path("/downloads/Weak/origin.yaml").write_text(
    "Name: Weak\nEdition year: 2001\nCatalog number: 0042\n"
    "Edition: null\nUploaded: 2020-02-30\nPermalink: private\n"
)
Path("/downloads/Absent/origin.yaml").write_text("Name: [broken")
shutil.copytree("/downloads/Exact", "/downloads/Duplicate")
report = [sys.executable, "/observer/inbox.py"]
attempt = subprocess.check_output(
    [*report, "waiting", "/downloads/Weak"], text=True
).strip()
os.environ["BEETS_UI_ATTEMPT"] = attempt
subprocess.run([*report, "queued"], check=True)
subprocess.run(
    [
        "beet",
        "import",
        "-q",
        "/downloads/Weak",
        "/downloads/Exact",
        "/downloads/Duplicate",
        "/downloads/Outage",
        "/downloads/Partial",
        "/downloads/Silent",
        "/downloads/Absent",
    ],
    check=True,
)
subprocess.run([*report, "finished"], check=True)
(config / "skips").write_text("skip /downloads/Exact\nskip /downloads/Missing\n")
subprocess.run(["beet", "inbox-snapshot", "--skip-log", "/config/skips"], check=True)

feed = config / "inbox"
snapshot = json.loads((feed / "library.json").read_bytes())
[album] = snapshot["albums"]
assert {j["history"][-1]["reason"] for j in snapshot["skips"]} == {
    "possible_match",
    "source_missing",
}
jobs = {}
for path in feed.glob("*.json"):
    if path.name != "library.json":
        job = json.loads(path.read_bytes())
        jobs[Path(job["source"]).name] = job
assert jobs["Weak"]["id"] == attempt
assert [s["status"] for s in jobs["Weak"]["history"]] == [
    "waiting",
    "queued",
    "matching",
    "needs_review",
]
assert jobs["Weak"]["history"][-1]["reason"] == "weak"
assert len(jobs["Weak"]["candidates"]) == 2
assert jobs["Weak"]["tags"]["title"] == "Weak" and jobs["Weak"]["tags"]["label"] is None
origin = {k: v for k, v in jobs["Weak"]["origin_tags"].items() if v}
assert origin == {"title": "Weak", "year": 2001, "catalog": "0042"}
assert "private" not in json.dumps(jobs["Weak"])
assert jobs["Absent"]["origin"] and jobs["Absent"]["origin_tags"] is None
for match in jobs["Weak"]["candidates"]:
    assert match["provider"] == "MusicBrainz"
    assert abs(sum(p["weight"] for p in match["penalties"]) - match["distance"]) < 1e-9
    paired = {(t["length"], t["target_length"]) for t in match["mapping"]}
    if match["release_id"] == weak:
        assert paired == {(1.0, 1)} and len(match["mapping"]) == 2
        assert [t["length"] for t in match["extra"]] == [1.0] and not match["missing"]
    else:
        assert paired == {(1.0, 1), (1.0, 9)} and not match["extra"]
        [star] = [t for t in match["mapping"] if t["target"] == "Star"]
        assert (star["index"], star["medium"], star["medium_index"]) == (3, 2, 1)
[match] = jobs["Exact"]["candidates"]
assert not match["missing"] and not match["extra"]
assert jobs["Outage"]["history"][-1]["status"] == "failed"
assert jobs["Outage"]["history"][-1]["reason"] == "provider_failure"
assert jobs["Partial"]["history"][-1]["reason"] == "provider_failure"
assert [match["provider"] for match in jobs["Partial"]["candidates"]] == ["Vinyl"]
assert jobs["Absent"]["history"][-1]["reason"] == "empty_results"
assert jobs["Silent"]["history"][-1]["reason"] == "empty_results"
assert jobs["Duplicate"]["duplicates"] == [album["id"]]
assert jobs["Duplicate"]["history"][-1]["status"] == "duplicate"
assert jobs["Exact"]["album_id"] == album["id"]
assert jobs["Exact"]["downloaded"] == "2033-05-18T03:33:20+00:00"
assert jobs["Exact"]["stored"].keys() == jobs["Exact"]["tags"].keys()
assert jobs["Exact"]["stored"]["title"] == match["title"] == album["title"]
assert "stored" not in jobs["Weak"] and "stored" not in jobs["Duplicate"]
assert [
    name for name, job in jobs.items() if job["history"][-1]["status"] == "imported"
] == ["Exact"]
