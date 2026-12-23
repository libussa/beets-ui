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
pluginpath: [/proof,/observer]
plugins: musicbrainz offline inbox
library: /config/test.db
directory: /music
threaded: no
import:
  copy: yes
  duplicate_action: skip
""")
(config / "catalog.json").write_text(
    json.dumps(
        {
            "search": {
                "Weak": [weak, other],
                "Exact": [strong],
                "Duplicate": [strong],
                "Absent": [],
                "Outage": "error",
            },
            "releases": {
                weak: release("Cloud"),
                other: release("Wish"),
                strong: release("Exact"),
            },
        }
    )
)
for name in ("Weak", "Exact", "Absent", "Outage"):
    source(name)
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
assert jobs["Outage"]["history"][-1]["status"] == "failed"
assert jobs["Outage"]["history"][-1]["reason"] == "provider_failure"
assert jobs["Absent"]["history"][-1]["reason"] == "empty_results"
assert jobs["Duplicate"]["duplicates"] == [album["id"]]
assert jobs["Duplicate"]["history"][-1]["status"] == "duplicate"
assert jobs["Exact"]["album_id"] == album["id"]
assert [
    name for name, job in jobs.items() if job["history"][-1]["status"] == "imported"
] == ["Exact"]
