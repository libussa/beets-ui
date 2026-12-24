"""Worker check inside the pinned Beets image, using synthetic data only."""

import fcntl
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from uuid import UUID

from beets.library import Item, Library
from mutagen.flac import FLAC
from synthetic import file_hashes, release, snapshot, source

config = Path("/config")
feed = config / "inbox"
assert not any(config.iterdir())
parts = {
    "requests": ["Good", "Duplicate"],
    "changes": ["Changed", "Gone", "Altered", "Outage", "Swap", "Drop", "Truncate"],
    "crashes": ["KillEarly", "KillCopy", "KillDone"],
    "restarts": ["KillBoth", "Replaced", "Stolen", "Twin", "Waiting"],
    "plugins": ["Converted"],
    "providers": ["Record", "Linked", "Killed", "Auto"],
    "as_is": [
        "Plain",
        "Unknown",
        "Offline",
        "Same",
        "Edited",
        "Cut",
        "Late",
        "Mixed",
        "Remixed",
        "Untitled",
    ],
    "automatic": [
        "Back",
        "Dead",
        "Held",
        "Chosen",
        "Sure",
        "Ready",
        "Twice",
        "Asked",
        "Moved",
    ],
    "retries": ["Down", "Strong", "Skipped", "Broken", "Discs", "Linked"],
    "discs": ["Siblings", "Cut"],
    "layouts": ["Nest", "Empty", "Left", "Double", "Edition"],
    "library": ["Good"],
    "scan": ["Good"],
    "repair": ["Lost", "Short"],
    "refresh": ["Good", "Cut"],
    "delete": ["Gone", "Killed", "Stuck", "Kept", "Halted"],
    "missed": ["Seen", "Alone", "Pair", "Fresh", "Busy", "Again", "Dead", "Half"],
    "pause": ["Good", "Later"],
    "watch": [
        *("Old", "New", "Named", "Weak", "Down", "Grows", "Later", "Killed", "Paused"),
        *("Disc CD1", "Disc CD2", "Off", "Sooner", "Told é+&", "Wait"),
        *("One", "Two", "Trade"),
    ],
    "replace": ["Old", "Both", "Swap", "Killed", "Late", "Auto"],
}
part = sys.argv[1]
names = parts[part]
ids = {name: str(UUID(int=n)) for n, name in enumerate(names, 1)}
spare = str(UUID(int=99))
# Hostile settings. Only the worker's own session protects the library and
# downloads, and the watcher's skips are recorded as done.
(config / "config.yaml").write_text("""
pluginpath: [/checks, /config/plugins]
plugins: musicbrainz offline crash inbox worker
library: /config/test.db
directory: /music
threaded: no
import:
  move: yes
  delete: yes
  incremental: yes
  duplicate_action: remove
worker:
  lock: /config/lock
""")
if part == "plugins":
    # One deletes originals on its own. The other keeps the release out of tags.
    settings = (
        (config / "config.yaml")
        .read_text()
        .replace("crash inbox", "crash failing convert zero inbox")
    )
    (config / "config.yaml").write_text(
        settings
        + "convert: {auto: yes, delete_originals: yes, format: mp3}\n"
        + "zero: {fields: mb_albumid}\n"
    )
(config / "lock").touch()
(config / "plugins").mkdir()
(config / "plugins/failing.py").write_text("""
from beets.metadata_plugins import MetadataSourcePlugin
class FailingPlugin(MetadataSourcePlugin):
    def album_for_id(self, album_id):
        return None
    track_for_id = album_for_id
    def candidates(self, *args, **kwargs):
        raise RuntimeError("expired token")
    item_candidates = candidates
""")
# Numbers its releases, as Discogs does. Beets reads its links by its name.
(config / "plugins/records.py").write_text("""
import json
from pathlib import Path
from beets.autotag import AlbumInfo, TrackInfo
from beets.metadata_plugins import MetadataSourcePlugin
class RecordsPlugin(MetadataSourcePlugin):
    data_source = "Discogs"
    def known(self):
        return json.loads(Path("/config/catalog.json").read_text())["discogs"]
    def album_for_id(self, album_id):
        key = self._extract_id(album_id)
        data = key and self.known().get(str(int(key)))
        return data and AlbumInfo(
            album_id=int(key),
            data_source="Discogs",
            data_url="https://www.discogs.com/release/" + key,
            discogs_albumid=key,
            artist=data["artist"],
            album=data["album"],
            tracks=[TrackInfo(**track) for track in data["tracks"]],
        )
    def candidates(self, items, artist, album, va_likely):
        found = [k for k, data in self.known().items() if data.get("for") == album]
        return filter(None, map(self.album_for_id, found))
    def track_for_id(self, track_id):
        return None
    def item_candidates(self, item, artist, title):
        return []
""")
(config / "plugins/rewrite.py").write_text("""
from beets.plugins import BeetsPlugin
class RewritePlugin(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("import_task_start", self.start)
    def start(self, task):
        for item in task.items:
            item.album = "Rewritten " + task.paths[0].decode()
""")
(config / "plugins/crash.py").write_text("""
import os, signal
from pathlib import Path
from beets.plugins import BeetsPlugin
class Crash(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("import_task_start", lambda task: self.at("start", task))
        self.register_listener("item_copied", lambda item: self.at("copy"))
        self.register_listener("import_task_choice", lambda task: self.at("choice", task))
        self.register_listener("item_removed", self.removed)
        self.register_listener("after_write", lambda item: self.at("write"))
        self.register_listener("import_task_files", lambda task: self.at("files", task))
    def removed(self, item):
        plan = Path("/config/crash")
        if plan.exists() and plan.read_text() == "raise" and item.track == 2:
            plan.unlink()
            raise RuntimeError("controlled failure")
        if item.track == 2:
            self.at("removed")
    def at(self, stage, task=None):
        swap = Path("/config/swap")
        if stage == "start" and swap.exists():
            if task.items[0].filepath.parent.name == swap.read_text():
                swap.write_bytes(task.items[0].filepath.read_bytes())
                swap.rename("/config/swapped")
                task.items[0].filepath.write_bytes(task.items[1].filepath.read_bytes())
        plan = Path("/config/crash")
        if plan.exists() and plan.read_text().split()[0] == stage:
            words = plan.read_text().split()
            plan.unlink()
            if "swap" in words:
                return task.items[0].filepath.write_bytes(task.items[1].filepath.read_bytes())
            if "drop" in words:
                return task.items[0].filepath.unlink()
            if "truncate" in words:
                task.items[0].filepath.write_bytes(b"fLaC")
            if "both" in words:
                os.kill(os.getppid(), signal.SIGKILL)
            os.kill(os.getpid(), signal.SIGKILL)
""")
# Tags say one thing and the release another, so nothing imports unattended.
releases = {ids[name]: release(name[::-1] + " Unrelated") for name in names}
if part == "requests":
    releases[ids["Duplicate"]] = release("dooG Unrelated")
if part == "replace":  # Every download is another copy of the same album.
    releases = {key: release("dlO Unrelated") for key in releases}
    releases[ids["Auto"]] = release("Auto")
releases[spare] = release("Spare")
catalog = {
    "search": {name: [ids[name], spare] for name in names},
    "releases": releases,
}


def save():
    (config / "catalog.json").write_text(json.dumps(catalog))


def jobs(name):
    found = [
        json.loads(p.read_bytes()) for p in feed.glob("*.json") if p.stat().st_size
    ]
    found = [j for j in found if Path(j.get("source", "")).name == name]
    return sorted(found, key=lambda j: j["history"][-1]["at"])


def post(job, key, token="secret", operation=None, **extra):
    # Without a release, match again.
    request = urllib.request.Request(
        "http://127.0.0.1:8338/" + (operation or ("accept" if key else "retry")),
        json.dumps({"job": job, "release": key, **extra}).encode(),
        {"Authorization": "Bearer " + token},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response).get("attempt")
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)["error"]


def outcome(attempt):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = json.loads((feed / f"{attempt}.json").read_bytes())
        last = job["history"][-1]
        if last["status"] in ("needs_review", "duplicate", "failed", "imported"):
            return last["status"], last["reason"], job
        time.sleep(0.1)
    raise AssertionError("No outcome")


def accept(name, album=None):
    status, attempt = post(jobs(name)[-1]["id"], ids[album or name])
    assert status == 202, attempt
    return outcome(attempt)


def start():
    process = subprocess.Popen(
        ["beet", "worker"],
        env={
            **os.environ,
            "BEETS_UI_WORKER_TOKEN": "secret",
            "BEETS_UI_IMPORT_TOKEN": "limited",
        },
    )
    for _ in range(100):
        try:
            post("x", spare)
            return process
        except urllib.error.URLError:
            time.sleep(0.1)
    raise AssertionError("Worker did not start")


def reviewed_title(job):
    matches = {match["release_id"]: match for match in job["candidates"]}
    return matches[job["release_id"]]["title"]


def albums():
    rows, _ = snapshot(config / "test.db")
    return sum(row.startswith('INSERT INTO "albums"') for row in rows)


if part == "retries":
    catalog["search"] |= {"Down": "error", "Strong": [], "Linked": []}
    # A third track that the files lack, which this policy hides from searches.
    third = {"title": "Star", "track_id": spare, "index": 3, "medium_index": 3}
    releases[ids["Linked"]]["tracks"].append(
        {**third, "medium": 1, "medium_total": 3, "length": 1}
    )
    with (config / "config.yaml").open("a") as settings:
        settings.write("match: {ignored: missing_tracks}\n")
    releases[ids["Strong"]] = release("Strong")
if part == "replace":
    catalog["search"]["Auto"] = []
if part == "missed":
    with (config / "config.yaml").open("a") as settings:
        settings.write("  downloads: [/downloads, /nowhere]\n  missed_minutes: 0.05\n")
if part == "repair":
    settings = (config / "config.yaml").read_text()
    (config / "config.yaml").write_text(
        settings.replace("crash inbox", "crash fetchart inbox")
        + "  downloads: [/downloads]\nfetchart: {auto: no, sources: filesystem}\n"
    )
if part == "scan":
    with (config / "config.yaml").open("a") as settings:
        settings.write("  missed_minutes: 0.02\n")
if part == "delete":
    with (config / "config.yaml").open("a") as settings:
        settings.write("clutter: [origin.yaml, scans, '*.log']\n")
if part == "providers":
    catalog["search"] = {name: [] for name in names}
    catalog["discogs"] = {
        "1001": {**release("Unrelated A"), "for": "Record"},
        "1002": release("Unlisted"),
        "1003": {**release("Unrelated B"), "for": "Killed"},
    }
    catalog["search"]["Auto"] = "error"
    settings = (config / "config.yaml").read_text()
    (config / "config.yaml").write_text(
        settings.replace("crash inbox", "crash records inbox")
        # More than enough to last until the check needs them.
        + f"  retry_minutes: {[0.05] * 50}\n  downloads: [/downloads]\n"
        # Otherwise every match counts as weak, as no file names its provider.
        + "records: {data_source_mismatch_penalty: 0}\n"
    )
if part == "automatic":
    down = ("Back", "Dead", "Held", "Sure", "Ready", "Twice", "Moved")
    catalog["search"] |= dict.fromkeys(down, "error")
    releases |= {ids[name]: release(name) for name in ("Sure", "Ready", "Moved")}
    with (config / "config.yaml").open("a") as settings:
        settings.write("  retry_minutes: [0.05, 0.05, 0.05]\n")
if part == "pause":
    catalog["search"]["Later"] = "error"
    with (config / "config.yaml").open("a") as settings:
        settings.write("  retry_minutes: [0.15]\n")
        settings.write("  downloads: [/downloads]\n  missed_minutes: 0.05\n")
if part == "watch":
    releases |= {ids[name]: release(name) for name in names if name != "Weak"}
    catalog["search"]["Down"] = "error"
    # A link, so that the disk can go and come back.
    (config / "empty").mkdir()
    (config / "in").symlink_to("/config/empty")
    with (config / "config.yaml").open("a") as settings:
        settings.write("  downloads: [/config/in]\n  missed_minutes: 0.05\n")
        settings.write("  retry_minutes: [0.05]\n  watch: yes\n  settle_seconds: 1\n")
        settings.write("  wait_for: origin.yaml\n  wait_seconds: 5\n")
if part == "as_is":
    catalog["search"] |= {"Unknown": [], "Offline": "error", "Edited": "error"}
    settings = (config / "config.yaml").read_text()
    (config / "config.yaml").write_text(settings.replace("crash", "crash rewrite"))
save()
for name in {"missed": names[:1], "watch": []}.get(part, names):
    source(name)
if part == "as_is":
    for path in Path("/downloads/Same").glob("*.flac"):
        tags = FLAC(path)
        tags["album"] = "Plain"
        tags.save()
    for name in ("Mixed", "Remixed"):
        for n, artist, album in ((1, "Alice", "Both"), (2, "Bob", "Else")):
            tags = FLAC(f"/downloads/{name}/{n}.flac")
            tags.update({"artist": artist, "album": album})
            tags.save()
    for path in Path("/downloads/Untitled").glob("*.flac"):
        tags = FLAC(path)
        del tags["album"]
        tags.save()
    Path("/downloads/Mixed/3.flac").write_bytes(b"damaged")
if part == "automatic":  # Another copy of the same album
    for path in Path("/downloads/Twice").glob("*.flac"):
        tags = FLAC(path)
        tags["album"] = "Ready"
        tags.save()
if part == "retries":
    shutil.copytree("/downloads/Skipped", "/downloads/Boxed")
    for name in ("Discs", "Boxed"):
        for n in (1, 2):
            disc = Path("/downloads", name, f"CD{n}")
            disc.mkdir()
            (disc.parent / f"{n}.flac").rename(disc / "01.flac")
if part == "discs":
    for name in names:
        for n in (1, 2):
            disc = Path(f"/downloads/{name} CD{n}")
            disc.mkdir()
            Path(f"/downloads/{name}/{n}.flac").rename(disc / "01.flac")
            catalog["search"][disc.name] = catalog["search"][name]
        Path("/downloads", name).rmdir()
    save()
if part == "layouts":
    root = Path("/downloads")
    for name in names:
        if name == "Edition":
            shutil.copytree(root / name, root / f"{name} [CD] (1991)")
            (root / name).rename(root / f"{name} [CD] (2011)")
            continue
        (root / name).rename(root / f"{name} CD1")
        (root / f"{name} CD2").mkdir()
        (root / f"{name} CD1/2.flac").rename(root / f"{name} CD2/2.flac")
    (root / "Nest CD2/FLAC").mkdir()
    (root / "Nest CD2/2.flac").rename(root / "Nest CD2/FLAC/2.flac")
    (root / "Empty CD3").mkdir()
    (root / "Left CD1/1.flac").rename(root / "Left CD2/1.flac")
    (root / "Left CD1/cover.txt").write_text("no audio")
    for folder in root.iterdir():
        catalog["search"][folder.name] = catalog["search"][folder.name.split()[0]]
    catalog["search"]["FLAC"] = catalog["search"]["Nest"]
    save()
    # It returns tasks from the event the worker uses to join discs.
    settings = (config / "config.yaml").read_text()
    (config / "config.yaml").write_text(settings.replace("crash", "crash filefilter"))
downloads = file_hashes(Path("/downloads"))
if part in ("retries", "discs", "layouts"):
    subprocess.run(["beet", "import", "-q", "/downloads"], check=True)
elif part != "watch":
    subprocess.run(
        ["beet", "import", "-q", *map(str, sorted(Path("/downloads").iterdir()))],
        check=True,
    )
    assert all(jobs(p.name)[-1]["content"] for p in Path("/downloads").iterdir())
else:
    subprocess.run(["beet", "stats"], check=True)
    feed.mkdir()
assert albums() == 0

# No lock file or no token: refuse to start.
assert subprocess.run(["beet", "worker"], check=False).returncode
(config / "lock").unlink()
assert subprocess.run(
    ["beet", "worker"], env={**os.environ, "BEETS_UI_WORKER_TOKEN": "x"}, check=False
).returncode
(config / "lock").touch()

(feed / ("0" * 32 + ".json")).touch()  # Lost to a power failure


def requests():
    good = jobs("Good")[-1]["id"]
    assert post(good, ids["Good"], "wrong") == (401, "unauthorized")
    assert post("../library", ids["Good"]) == (409, "unknown_job")
    assert post(good, str(UUID(int=77))) == (409, "unknown_release")

    # Wait for the watcher's lock. A repeated request is the same request.
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        status, attempt = post(good, ids["Good"])
        assert status == 202 and post(good, ids["Good"]) == (202, attempt)
        assert post(good, spare) == (409, "already_decided")
        time.sleep(2)
        assert jobs("Good")[-1]["history"][-1]["status"] == "queued" and albums() == 0
    status, _, job = outcome(attempt)
    assert status == "imported" and job["album_id"] and job["decision"] == "manual"
    assert job["stored"]["title"] == reviewed_title(job)
    assert post(good, ids["Good"]) == (202, attempt) and albums() == 1
    assert post(attempt, ids["Good"]) == (409, "not_reviewable")
    tags = [FLAC(path) for path in Path("/music").rglob("*.flac")]
    assert [t["musicbrainz_albumid"] for t in tags] == [[ids["Good"]]] * 2

    # Same artist and album as Good, with a remove policy configured.
    before = snapshot(config / "test.db", Path("/music"))
    status, _, job = accept("Duplicate")
    assert status == "duplicate" and job["duplicates"]
    assert snapshot(config / "test.db", Path("/music")) == before


def changes():
    (Path("/downloads/Changed") / "origin.yaml").write_text("Name: Changed")
    assert accept("Changed")[:2] == ("needs_review", "source_changed")
    assert accept("Changed")[0] == "imported"  # Reviewed again with the new files
    (Path("/downloads/Changed") / "origin.yaml").unlink()

    releases.pop(ids["Gone"])
    releases[ids["Altered"]]["year"] = 2020
    outage = releases[ids["Outage"]]
    releases[ids["Outage"]] = "error"
    save()
    before = snapshot(config / "test.db", Path("/music"))
    assert accept("Gone")[:2] == ("needs_review", "release_missing")
    assert accept("Altered")[:2] == ("needs_review", "release_changed")
    assert accept("Outage")[:2] == ("failed", "provider_failure")
    assert snapshot(config / "test.db", Path("/music")) == before
    releases[ids["Outage"]] = outage
    save()
    # The new attempt carries what is needed to review again and retry.
    assert accept("Altered")[0] == "imported" and accept("Outage")[0] == "imported"
    assert albums() == 3

    # Files that change after the review, during the lookup or before the copy.
    track = Path("/downloads/Swap/1.flac")
    original = track.read_bytes()
    plan.write_text("start swap")
    count = albums()
    assert (
        accept("Swap")[:2] == ("needs_review", "source_changed") and albums() == count
    )
    track.write_bytes(original)
    track = Path("/downloads/Drop/1.flac")
    original = track.read_bytes()
    plan.write_text("choice drop")
    assert accept("Drop")[:2] == ("failed", "partial_import")
    track.write_bytes(original)
    plan.write_text("files truncate")
    assert accept("Truncate")[:2] == ("failed", "partial_import")


def crashes():
    plan.write_text("start")
    assert accept("KillEarly")[:2] == ("failed", "interrupted") and albums() == 0
    assert accept("KillEarly")[0] == "imported" and albums() == 1
    plan.write_text("copy")
    status, reason, job = accept("KillCopy")
    assert (status, reason) == ("failed", "partial_import") and job["duplicates"]
    before = snapshot(config / "test.db", Path("/music"))
    again = accept("KillCopy")
    assert again[:2] == ("failed", "partial_import")
    assert again[2]["duplicates"] == job["duplicates"]
    assert snapshot(config / "test.db", Path("/music")) == before
    # Without -d. The leftover rows still name files in the download.
    subprocess.run(
        ["beet", "remove", "-f", "-a", f"id:{job['duplicates'][0]}"], check=True
    )
    assert accept("KillCopy")[0] == "imported"
    plan.write_text("files")
    status, reason, job = accept("KillDone")
    assert (status, reason) == ("imported", "recovered") and job["album_id"]
    assert job["stored"]["title"] == reviewed_title(job)


def restarts():
    global worker
    # Lose the worker too. The next one settles the attempt it left behind.
    plan.write_text("files both")
    attempt = post(jobs("KillBoth")[-1]["id"], ids["KillBoth"])[1]
    assert worker.wait(20) == -signal.SIGKILL
    assert jobs("KillBoth")[-1]["history"][-1]["status"] == "importing"
    worker = start()
    assert outcome(attempt)[:2] == ("imported", "recovered")

    # The finished album is gone before anyone could check it.
    plan.write_text("files both")
    attempt = post(jobs("Replaced")[-1]["id"], ids["Replaced"])[1]
    assert worker.wait(20) == -signal.SIGKILL
    subprocess.run(
        ["beet", "remove", "-f", "-a", f"mb_albumid:{ids['Replaced']}"], check=True
    )
    worker = start()
    assert outcome(attempt)[:2] == ("failed", "outcome_unknown")

    (config / "in-place.yaml").write_text("import: {move: no, copy: no}")
    # Someone else adds the same release before the worker returns.
    plan.write_text("start both")
    attempt = post(jobs("Stolen")[-1]["id"], ids["Stolen"])[1]
    assert worker.wait(20) == -signal.SIGKILL
    subprocess.run(
        [
            "beet",
            "-c",
            "/config/in-place.yaml",
            "import",
            "-q",
            "-I",
            "-A",
            "-C",
            "-W",
            "/downloads/Twin",
        ],
        check=True,
    )
    subprocess.run(
        [
            "beet",
            "modify",
            "-y",
            "-a",
            "-W",
            "-M",
            "album:Twin",
            f"mb_albumid={ids['Stolen']}",
        ],
        check=True,
    )
    worker = start()
    assert outcome(attempt)[:2] == ("failed", "interrupted")
    # That album uses its source in place. It is healthy and must not be removed.
    assert accept("Twin")[:2] == ("failed", "source_in_library")

    # A request nobody started must not run by surprise after a restart.
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        attempt = post(jobs("Waiting")[-1]["id"], ids["Waiting"])[1]
        worker.kill()
        worker.wait()
        count = albums()
    worker = start()
    assert outcome(attempt)[:2] == ("failed", "interrupted") and albums() == count
    assert accept("Waiting")[0] == "imported" and albums() == count + 1


def with_plugins():
    # The other provider fails, but MusicBrainz still answers.
    status, reason, job = retry(jobs("Converted")[-1]["id"])
    assert (status, reason) == ("needs_review", "weak") and job["candidates"]
    assert accept("Converted")[0] == "imported"
    [first, _] = Path("/music").rglob("*.mp3")
    assert not Item.from_path(os.fsencode(first)).mb_albumid


def switching(album, job):
    """The album that Discogs numbers 1001 gets its release from MusicBrainz."""

    def compare():
        request = {"album": album, "switch": True}
        assert post(None, None, operation="refresh", **request) == (202, None)
        while get(f"refresh/{album}")[1]["refresh"]["status"] == "looking":
            time.sleep(0.1)
        return get(f"refresh/{album}")[1]["refresh"]

    def refused():
        found = compare()
        assert found["status"] == "failed", found
        return found["reason"]

    key = ids["Record"]
    before = snapshot(config / "test.db", Path("/music"))
    assert refused() == "not_on_musicbrainz"
    # A search takes what Beets would import by itself, and only a whole album.
    catalog["search"]["None"] = [key]
    releases[key] = release("Something else")
    save()
    assert refused() == "not_on_musicbrainz"
    releases[key] = release("Unrelated A")
    save()
    found = compare()["switch"]
    assert found == {"release_id": key, "distance": 0, "linked": False}
    catalog["search"]["None"] = "error"
    save()
    assert refused() == "provider_failure"
    # A link is enough, also when the names differ.
    catalog["links"] = {"1001": key}
    releases[key] = release("Unrelated, Again")
    short = releases[key]["tracks"].pop()
    save()
    assert refused() == "tracks_differ"
    releases[key]["tracks"].append(short)
    save()
    preview = compare()
    assert preview["switch"]["linked"] and preview["unmatched"] == []
    assert snapshot(config / "test.db", Path("/music")) == before
    request = {"album": album, "preview": preview["id"]}
    assert post(None, None, operation="retag", **request)[0] == 202
    while (found := get(f"refresh/{album}")[1]["refresh"])["status"] != "done":
        assert found["status"] in ("queued", "running"), found
        time.sleep(0.1)
    assert found["left"] == [], found
    shown = get(f"albums/{album}")[1]
    assert (shown["provider"], shown["release_id"]) == ("MusicBrainz", key)
    assert shown["title"] == "Unrelated, Again"
    for path in map(Path, shown["folders"]):
        for file in path.glob("*.flac"):
            assert Item.from_path(os.fsencode(file)).mb_albumid == key
    assert refused() == "not_discogs"
    # Its import is still known, also when Beets made it on its own.
    lib = Library(str(config / "test.db"), "/music")
    switched = lib.get_album(album)
    for item in switched.items():
        del item["beets_ui_attempt"]
        item.store()
    assert post(job, None) == (409, "not_retryable")


def providers():
    def provider(job):
        return job["provider"], job["release_id"]

    # A release that only Discogs has is accepted like any other.
    [found] = jobs("Record")[-1]["candidates"]
    assert provider(found) == ("Discogs", "1001")
    record = jobs("Record")[-1]["id"]
    assert post(record, "1001") == (409, "unknown_release")  # Not of MusicBrainz
    status, attempt = post(record, "1001", provider="Discogs")
    assert status == 202, attempt
    status, reason, job = outcome(attempt)
    assert (status, reason) == ("imported", None), reason
    assert provider(job) == ("Discogs", "1001")
    album = get(f"albums/{job['album_id']}")[1]
    assert provider(album) == ("Discogs", "1001")
    for path in Path("/music").rglob("*.flac"):
        assert Item.from_path(os.fsencode(path)).mb_albumid == "1001"
    # The metadata comes from there too, and has not changed since.
    assert post(None, None, operation="refresh", album=album["id"])[0] == 202
    while get(f"refresh/{album['id']}")[1]["refresh"]["status"] == "looking":
        time.sleep(0.1)
    assert get(f"refresh/{album['id']}")[1]["refresh"]["status"] == "same"
    switching(album["id"], attempt)

    # Beets reads the link. The start of this MusicBrainz ID is one of Discogs.
    linked = jobs("Linked")[-1]["id"]
    status, reason, job = retry(linked, "00001002-0000-0000-0000-000000000000")
    assert (status, reason) == ("needs_review", "release_missing")
    assert not job["candidates"]
    link = "https://www.discogs.com/release/1002-Artist-Unlisted"
    status, reason, job = retry(job["id"], link)
    assert (status, reason) == ("needs_review", "release_loaded")
    assert list(map(provider, job["candidates"])) == [("Discogs", "1002")]
    assert job["release_id"] is None

    # An import that a crash cut short is recognised by the same ID.
    plan.write_text("files")
    killed = jobs("Killed")[-1]["id"]
    status, attempt = post(killed, "1003", provider="Discogs")
    assert outcome(attempt)[:2] == ("imported", "recovered")

    # Beets ranks it first, so an automatic retry takes it.
    assert jobs("Auto")[0]["history"][-1]["reason"] == "provider_failure"
    # MusicBrainz is still down, which the report tells.
    catalog["discogs"]["1004"] = {**release("Auto"), "for": "Auto"}
    save()
    deadline = time.monotonic() + 30
    while jobs("Auto")[-1]["history"][-1]["status"] != "imported":
        assert time.monotonic() < deadline, jobs("Auto")[-1]["history"]
        time.sleep(0.2)
    job = jobs("Auto")[-1]
    assert job["decision"] == "automatic" and provider(job) == ("Discogs", "1004")
    assert job["unanswered"] == "MusicBrainz"
    assert jobs("Record")[0]["unanswered"] is None

    # A download is matched again with the release that its album has.
    next(Path("/music").rglob("Unrelated B/*.flac")).unlink()
    [album] = [a for a in get("albums")[1]["albums"] if a["title"] == "Unrelated B"]
    assert post(None, None, operation="find", album=album["id"])[0] == 202
    deadline = time.monotonic() + 20
    while jobs("Killed")[-1]["history"][-1]["reason"] != "download_found":
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert provider(jobs("Killed")[-1]) == ("Discogs", "1003")


def retry(job, release=None):
    status, attempt = post(job, release, operation="retry")
    assert status == 202, attempt
    return outcome(attempt)


def as_is(name):
    status, attempt = post(jobs(name)[-1]["id"], None, operation="as-is")
    assert status == 202, attempt
    return outcome(attempt)


def without_a_release():
    def copies(name):
        found = {}
        for path in Path("/music").rglob("*.flac"):
            if FLAC(path)["album"] == [name]:
                found[FLAC(path)["title"][0]] = path.read_bytes()
        return found

    # Another plugin changes the tags in memory. Those on disk are what count.
    plain = jobs("Plain")[-1]["id"]
    status, _, job = as_is("Plain")
    assert status == "imported" and job["decision"] == "as-is"
    assert job["album_id"] and job["release_id"] is None
    assert post(plain, None, operation="as-is") == (202, job["id"])
    assert post(plain, ids["Plain"]) == (409, "already_decided") and albums() == 1
    original = {
        title: Path(f"/downloads/Plain/{n}.flac").read_bytes()
        for n, title in ((1, "Sun"), (2, "Moon"))
    }
    assert copies("Plain") == original

    # No candidates, or no provider at all.
    assert jobs("Unknown")[-1]["history"][-1]["reason"] == "empty_results"
    assert as_is("Unknown")[0] == "imported"
    assert jobs("Offline")[-1]["history"][-1]["reason"] == "provider_failure"
    assert as_is("Offline")[0] == "imported" and albums() == 3

    # The files say Plain, which the library has under a remove policy.
    before = snapshot(config / "test.db", Path("/music"))
    status, _, job = as_is("Same")
    assert status == "duplicate" and job["duplicates"]
    extra = Path("/downloads/Edited/origin.yaml")
    extra.write_text("Name: Edited")
    assert as_is("Edited")[:2] == ("needs_review", "source_changed")
    extra.unlink()
    assert snapshot(config / "test.db", Path("/music")) == before

    # Beets stores an artist and title that need not be the most common ones.
    status, _, job = as_is("Mixed")
    kept = {"artist": "Various Artists", "title": "Both", "mixed": True, "unread": 1}
    assert status == "imported" and job["as_is"] == kept
    [album] = [
        a for a in snapshot(config / "test.db")[0] if "'Both'" in a and '"albums"' in a
    ]
    assert "'Various Artists'" in album
    assert as_is("Remixed")[0] == "duplicate" and albums() == 4
    untitled = jobs("Untitled")[-1]["id"]
    assert post(untitled, None, operation="as-is") == (409, "untitled")

    plan.write_text("copy")
    status, reason, job = as_is("Cut")
    assert (status, reason) == ("failed", "partial_import") and job["duplicates"]
    assert as_is("Cut")[:2] == ("failed", "partial_import")
    plan.write_text("files")
    status, reason, job = as_is("Late")
    assert (status, reason) == ("imported", "recovered") and job["album_id"]


def hold(key, hold):
    return post(key, None, operation="hold", hold=hold)


def automatic():
    global worker
    held = jobs("Held")[-1]["id"]
    assert hold(held, {"until": None}) == (202, None)
    for bad in ({"until": "2026-01-01T00:00:00"}, {"until": 5}, {}, "x"):
        assert hold(held, bad) == (400, "invalid_request")
    assert hold("x", None) == (409, "unknown_job")
    catalog["search"] |= {
        "Back": [ids["Back"], spare],
        "Sure": [ids["Sure"]],
        "Ready": [ids["Ready"]],
        "Twice": [ids["Ready"]],
        "Asked": "error",
        "Moved": [ids["Moved"]],
    }
    # A track of this one becomes another while Beets looks it up.
    (config / "swap").write_text("Moved")
    # The first import is killed once its files are in place.
    (config / "crash").write_text("files")
    # An import the user confirmed keeps its review instead.
    releases[ids["Chosen"]] = "error"
    save()
    assert accept("Chosen")[:2] == ("failed", "provider_failure")
    # The user already had a review of this one, so it is theirs to accept.
    assert retry(jobs("Asked")[-1]["id"])[:2] == ("failed", "provider_failure")
    catalog["search"]["Asked"] = [ids["Asked"]]
    releases[ids["Asked"]] = release("Asked")
    save()

    deadline = time.monotonic() + 40
    while len(jobs("Dead")) < 4 and time.monotonic() < deadline:
        time.sleep(0.2)
    outcome(jobs("Dead")[-1]["id"])
    time.sleep(5)  # Longer than any delay, so nothing else is due.
    dead = jobs("Dead")
    assert [job.get("retries", 0) for job in dead] == [0, 1, 2, 3]
    assert ["retry_at" in job for job in dead] == [True, True, True, False]
    assert all(job["history"][-1]["reason"] == "provider_failure" for job in dead)
    for before, after in pairwise(dead):
        assert after["history"][0]["at"] >= before["retry_at"]
    back = jobs("Back")[-1]
    assert back["history"][-1]["status"] == "needs_review" and back["retries"]
    assert len(back["candidates"]) == 2
    asked = jobs("Asked")[-1]
    assert asked["retries"] and asked["history"][-1]["reason"] == "strong_match"

    moved = jobs("Moved")[-1]
    assert moved["retries"] and moved["history"][-1]["reason"] == "source_changed"
    shutil.copy(config / "swapped", next(Path(moved["source"]).glob("1.flac")))

    # What the watcher would have imported is imported, but never over an album.
    sure, *pair = [jobs(name)[-1] for name in ("Sure", "Ready", "Twice")]
    assert {job["history"][-1]["status"] for job in pair} == {"imported", "duplicate"}
    imported = [job for job in (sure, *pair) if job.get("album_id")]
    assert sure in imported and albums() == len(imported) == 2
    assert {job["history"][-1]["reason"] for job in imported} == {None, "recovered"}
    assert {job["decision"] for job in imported} == {"automatic"}
    assert {job["release_id"] for job in imported} == {ids["Sure"], ids["Ready"]}
    assert len(jobs("Chosen")) == 2 and "retry_at" not in jobs("Chosen")[-1]
    assert hold(dead[0]["id"], None) == (409, "superseded")

    # A held lookup waits past its time. A deferred one resumes at its end.
    assert [job["id"] for job in jobs("Held")] == [held]
    until = (datetime.now(UTC) + timedelta(seconds=3)).isoformat()
    assert hold(held, {"until": until}) == (202, None)
    deadline = time.monotonic() + 20
    while len(jobs("Held")) == 1 and time.monotonic() < deadline:
        time.sleep(0.2)
    resumed = jobs("Held")[1]
    assert resumed["history"][0]["at"] >= until and "hold" not in resumed
    outcome(resumed["id"])
    assert hold(jobs("Held")[-1]["id"], {"until": None}) == (202, None)

    # A stale click gets the automatic attempt. A new request starts over.
    assert post(dead[0]["id"], None) == (202, dead[1]["id"])
    assert retry(dead[-1]["id"])[2]["retries"] == 0

    # One that is due waits for the watcher without a request, so that the user
    # can still set it aside.
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        time.sleep(6)
        assert not jobs("Dead")[-1]["retries"] and "retry_at" in jobs("Dead")[-1]

    # The watcher reads a reviewed album again. It stays with the user.
    catalog["search"]["Asked"] = "error"
    save()
    subprocess.run(["beet", "import", "-q", "-I", "/downloads/Asked"], check=True)
    again = jobs("Asked")[-1]
    assert (
        again["history"][-1]["reason"] == "provider_failure" and "request" not in again
    )
    catalog["search"]["Asked"] = [ids["Asked"]]
    save()
    deadline = time.monotonic() + 30
    while jobs("Asked")[-1]["history"][-1]["reason"] != "strong_match":
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert jobs("Asked")[-1]["retries"] and albums() == 2

    # A crash uses up that try, not the rest. The next waits for the UI first.
    # The round under way ends before, or it could start one of its own.
    deadline = time.monotonic() + 40
    while jobs("Dead")[-1]["retries"] != 3 and time.monotonic() < deadline:
        time.sleep(0.2)
    outcome(jobs("Dead")[-1]["id"])
    assert retry(jobs("Dead")[-1]["id"])[2]["retries"] == 0
    (config / "crash").write_text("start both")
    assert worker.wait(30)
    worker = start()
    began = time.time()
    deadline = time.monotonic() + 20
    while jobs("Dead")[-1]["retries"] != 2 and time.monotonic() < deadline:
        time.sleep(0.2)
    dead = jobs("Dead")
    assert dead[-2]["history"][-1]["reason"] == "interrupted"
    first = datetime.fromisoformat(dead[-1]["history"][0]["at"]).timestamp()
    assert first >= began + 1.5
    assert outcome(dead[-1]["id"])[1] == "provider_failure"


def get(path, token="secret", **params):
    request = urllib.request.Request(
        f"http://127.0.0.1:8338/{path}?{urllib.parse.urlencode(params)}",
        headers={"Authorization": "Bearer " + token},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            data = response.read()
            json_type = response.headers["Content-Type"] == "application/json"
            return response.status, json.loads(data) if json_type else data
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)["error"]


def browsing():
    assert accept("Good")[0] == "imported"
    lib = Library(str(config / "test.db"), "/music")
    picture = b"\x89PNG\r\n\x1a\nrest"
    for n, (artist, title, song, kind) in enumerate(
        [
            ("Björk", "Début", "Venus 100%", "MP3"),
            ("Abel", "Later", "Moon", "FLAC"),
            ("Zed", "Old", "Under_score", "FLAC"),
        ],
        1,
    ):
        item = Item(albumartist=artist, artist=artist, album=title, title=song)
        item.update(
            {"format": kind, "year": 1990 + n, "path": f"/music/{n}.x".encode()}
        )
        album = lib.add_album([item])
        album.added = n  # Older than the import
        album.store()
    Path("/music/art.png").write_bytes(picture)
    album.artpath = b"/music/art.png"
    album.store()
    Path("/downloads/link").symlink_to("/music/art.png")
    before = snapshot(config / "test.db")

    def titles(**params):
        status, page = get("albums", **params)
        assert status == 200, page
        return [a["title"] for a in page["albums"]]

    good = "dooG Unrelated"
    assert titles() == [good, "Old", "Later", "Début"]
    assert titles(sort="artist") == ["Later", good, "Début", "Old"]
    assert titles(sort="year")[:3] == ["Old", "Later", "Début"]
    assert titles(q="bjork DEBUT") == titles(q="björk 1991") == ["Début"]
    assert titles(q="100%") == ["Début"] and titles(q="under_s") == ["Old"]
    assert titles(q="moon") == [good, "Later"] and titles(q="r_o") == []
    assert titles(q="moon", format="FLAC", sort="artist") == ["Later", good]
    assert titles(format="MP3") == ["Début"]
    page = get("albums", offset=1, limit=2)[1]
    assert [a["title"] for a in page["albums"]] == ["Old", "Later"]
    assert page["total"] == 4 and page["formats"] == ["FLAC", "MP3"]

    status, found = get(f"albums/{get('albums')[1]['albums'][0]['id']}")
    assert status == 200, found
    assert found["tracks"] == 2 and found["release_id"] == ids["Good"]
    files = list(Path(found["folders"][0]).iterdir())
    assert sorted(t["file"] for t in found["items"]) == sorted(f.name for f in files)
    assert found["size"] == sum(f.stat().st_size for f in files)
    assert [t["title"] for t in found["items"]] == ["Sun", "Moon"]
    [gone] = get(f"albums/{album.id}")[1]["items"]
    assert gone["size"] is None

    assert get(f"albums/{album.id}/art") == (200, picture)
    album.artpath = b"/downloads/link"
    album.store()
    for path in (f"albums/{album.id}/art", f"albums/{album.id - 1}/art", "albums/99"):
        assert get(path) == (404, "not_found")
    for path in ("albums/99/art", "library", "albums/1/other", "../config.yaml"):
        assert get(path) == (404, "not_found")
    for bad in ({"sort": "id; DROP"}, {"lib": "x"}, {"limit": "x"}, {"offset": 2**70}):
        assert get("albums", **bad) == (400, "invalid_request")
    assert get("albums", token="other") == (401, "unauthorized")
    album.artpath = b"/music/art.png"
    album.store()
    assert snapshot(config / "test.db") == before
    Path("/downloads/link").unlink()


def scanning():
    def look():
        assert post(None, None, operation="scan") == (202, None)
        for _ in range(100):
            status, answer = get("scan")
            assert status == 200
            if not answer["running"]:
                return answer
            time.sleep(0.1)
        raise AssertionError("The scan did not end")

    def finding(title):
        [found] = [a for a in answer["result"]["findings"] if a["title"] == title]
        return found["missing"], found["gone"], found["art"]

    assert get("scan")[1] == {"running": False, "error": None, "result": None}
    assert accept("Good")[0] == "imported"
    lib = Library(str(config / "test.db"), "/music")

    def add(title, numbers, lose=(), **fields):
        """Tracks given as (disc, track, total), with files unless lost."""
        folder = Path("/music") / title
        folder.mkdir()
        items = []
        for disc, track, total in numbers:
            path = folder / f"{disc}-{track}.mp3"
            if (disc, track) not in lose:
                path.touch()
            item = Item(albumartist="A", album=title, disc=disc, track=track)
            item.update({"tracktotal": total, "path": os.fsencode(path), **fields})
            items.append(item)
        album = lib.add_album(items)
        (folder / "cover.png").touch()
        album.artpath = os.fsencode(folder / "cover.png")
        album.store()
        return album

    add("Whole", [(1, 1, 2), (1, 2, 2)])
    add("Through", [(1, 1, 3), (2, 2, 3), (2, 3, 3)], disctotal=2)
    add("Gap", [(1, n, 7) for n in (1, 2, 6)])
    add("Unnumbered", [(1, 0, 3), (1, 0, 3)])
    twice = add("Twice", [(1, 1, 3), (1, 2, 3), (1, 3, 3)])
    for item in twice.items():
        if item.track == 2:
            item.track = 1
            item.store()
    add("Discs", [(1, 1, 1), (2, 1, 2)], disctotal=3)
    add("Untold", [(1, 1, 0)])
    add("Lost", [(1, 1, 2), (1, 2, 2)], lose=[(1, 2)])
    bare = add("Bare", [(1, 1, 1)])
    bare.artpath = b"/music/Bare/other.png"
    bare.store()
    # Other pressings and copies, and two albums that only share a name.
    one = [(1, 1, 1)]
    group, other, key = (str(UUID(int=n)) for n in (50, 51, 52))
    add("Copy 1", one, mb_albumid=key, mb_releasegroupid=group)
    add("Copy 2", one, mb_albumid=key, mb_releasegroupid=group)
    add("Copy 3", one, mb_albumid=other, mb_releasegroupid=group)
    # Providers can use the same ID, and an album may not say whose it has.
    add("Press 1", one, mb_albumid="101", data_source="Discogs")
    add("Press 2", one, mb_albumid="101", data_source="Deezer")
    add("Press 3", one, mb_albumid="101", data_source="Discogs")
    add("Blue", one, album="Self", mb_releasegroupid=other)
    add("Green", one, album="Self", mb_releasegroupid=key)
    add("Name 1", one, album="L\u00e9 Nom!", mb_albumid="103", mb_releasegroupid="0")
    add("Name 2", one, album="le nom", albumartist="a.", mb_albumid="103")
    add("Press 4", one, mb_albumid="104", data_source="Discogs")
    catalog["links"] = {"101": key}
    save()
    lib.add(Item(title="Single", path=b"/music/single.mp3"))
    # Beside an album, a log belongs there and a second copy does not.
    for name in ("Whole/rip.log", "Whole/Scans/back.jpg", "Whole/1-1 (1).mp3"):
        path = Path("/music", name)
        path.parent.mkdir(exist_ok=True)
        path.touch()
    for name in ("Old/Album/1.mp3", "Old/Album/1.log", "Empty/art.jpg", ".x/1.mp3"):
        path = Path("/music", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"four")
    # The same folder by another name holds no strays.
    Path("/music/Linked").symlink_to("/music/Real")
    Path("/music/Real").mkdir()
    Path("/music/Real/1.mp3").touch()
    linked = Item(albumartist="A", album="Linked", path=b"/music/Linked/1.mp3")
    lib.add_album([linked])
    time.sleep(1.5)
    Path("/music/new.mp3").touch()  # Perhaps being imported
    before = snapshot(config / "test.db", Path("/music"))
    answer = look()
    assert answer["error"] is None
    result = answer["result"]
    assert finding("Gap")[0] == {"count": 4, "notes": ["track 3–5, 7"]}
    assert finding("Unnumbered")[0] == {"count": 1, "notes": ["1 of 3 tracks"]}
    assert finding("Twice")[0] == {
        "count": 1,
        "notes": ["track 2 (not certain, as track 1 is there more than once)"],
    }
    assert finding("Discs")[0] == {
        "count": 1,
        "notes": ["disc 2 track 2", "all of disc 3"],
    }
    assert finding("Lost") == (None, ["1-2.mp3"], None)
    assert finding("Bare") == (None, [], "gone")
    assert finding("dooG Unrelated") == (None, [], "none")
    assert {a["title"] for a in result["findings"]} == {
        *(
            "Gap",
            "Unnumbered",
            "Twice",
            "Discs",
            "Lost",
            "Bare",
            "Linked",
            "dooG Unrelated",
        )
    }
    assert result["loose"] == ["single.mp3"] and result["unknown"] == 2
    assert result["beside"] == 3 and result["albums"] == 22
    assert [a["title"] for a in result["switchable"]] == ["Press 1", "Press 3"]
    assert [
        (g["reason"], [a["title"] for a in g["albums"]]) for g in result["duplicates"]
    ] == [
        ("release", ["Copy 1", "Copy 2"]),
        ("release", ["Press 1", "Press 3"]),
        ("name", ["L\u00e9 Nom!", "le nom"]),
        ("edition", ["Copy 1", "Copy 2", "Copy 3"]),
    ]
    assert [
        (f["folder"], f["audio"], f["files"], f["size"]) for f in result["folders"]
    ] == [
        ("Old/Album", 1, 2, 8),
        ("Whole", 1, 1, 0),
        ("Empty", 0, 1, 4),
    ]
    assert snapshot(config / "test.db", Path("/music")) == before

    catalog["links"] = "error"
    save()
    result = look()["result"]
    assert result["switchable"] is None and len(result["duplicates"]) == 4

    # An empty disk is not a library of lost albums. The last result stays.
    folders = list(Path("/music").iterdir())
    for folder in folders:
        folder.rename(Path("/music") / ("." + folder.name))
    answer = look()
    assert answer == {"running": False, "error": "music_unavailable", "result": result}
    for folder in folders:
        (Path("/music") / ("." + folder.name)).rename(folder)


def repairing():
    lib = Library(str(config / "test.db"), "/music")

    def ask(what, album):
        status, answer = post(None, None, operation=what, album=album)
        if status != 202:
            return answer
        for _ in range(100):
            found = get(f"repairs/{album}")[1][what]
            if found["status"] not in ("queued", "running"):
                return found
            time.sleep(0.1)
        raise AssertionError("No answer")

    def add(title, *names, length=1):
        folder = Path("/music") / title
        folder.mkdir()
        items = []
        for n, name in enumerate(names, 1):
            (folder / f"{n}.mp3").touch()
            item = Item(albumartist="A", album=title, title=name, track=n)
            item.length = length
            item.path = os.fsencode(folder / f"{n}.mp3")
            items.append(item)
        return lib.add_album(items)

    def replace(name, attempt, album):
        status, reason, job = outcome(attempt)
        assert (status, reason) == ("duplicate", "download_found"), (status, reason)
        assert job["duplicates"] == [album] and job["content"]
        revision = get(f"albums/{album}")[1]["revision"]
        existing = {"album": album, "revision": revision}
        status, attempt = post(job["id"], ids[name], existing=existing)
        assert status == 202, attempt
        status, _, job = outcome(attempt)
        assert status == "imported"
        for _ in range(50):
            if lib.get_album(album) is None:
                return job["album_id"]
            time.sleep(0.1)
        raise AssertionError("The old album is still there")

    lost = accept("Lost")[2]["album_id"]
    folder = Path(get(f"albums/{lost}")[1]["folders"][0])
    assert not get(f"albums/{lost}")[1]["covered"]
    assert ask("cover", lost)["status"] == "not_found"
    (folder / "front.jpg").write_bytes(b"\xff\xd8\xffart")
    assert ask("cover", lost)["status"] == "done"
    assert get(f"albums/{lost}")[1]["covered"]
    assert ask("cover", lost) == "has_cover" and ask("cover", 99) == "unknown_album"
    # Two albums in one folder would overwrite each other's cover.
    crowd = add("Crowd", "One")
    item = Item(album="Guest", albumartist="A", path=b"/music/Crowd/guest.mp3")
    lib.add_album([item])
    assert ask("cover", crowd.id) == "shared_folder"

    # The download it came from has nothing to add, until a file is gone.
    assert ask("find", lost)["status"] == "no_better"
    assert len(jobs("Lost")) == 2
    next(folder.glob("*.flac")).unlink()
    found = ask("find", lost)
    assert found["status"] == "done", found
    new = replace("Lost", found["attempt"], lost)
    items = get(f"albums/{new}")[1]["items"]
    assert len(items) == 2 and all(track["size"] for track in items)

    # An album from before the worker, known only by its name and tracks.
    short = add("Short", "Sun").id
    found = ask("find", short)
    assert found["status"] == "done", found
    assert get(f"albums/{replace('Short', found['attempt'], short)}")[1]["tracks"] == 2
    assert (
        ask("find", add("Never had", "Else", "Where", length=50).id)["status"]
        == "not_found"
    )
    for bad in ("1", None, True):
        assert post(None, None, operation="find", album=bad)[0] == 400


def refreshing():
    def ended(album):
        for _ in range(100):
            found = get(f"refresh/{album}")[1]["refresh"]
            if found["status"] not in ("looking", "queued", "running"):
                return found
            time.sleep(0.1)
        raise AssertionError("No answer")

    def compare(album):
        status, answer = post(None, None, operation="refresh", album=album)
        return ended(album) if status == 202 else answer

    def apply(album, preview):
        request = {"album": album, "preview": preview["id"]}
        status, answer = post(None, None, operation="retag", **request)
        return ended(album) if status == 202 else answer

    def rows(preview):
        assert preview["status"] == "ready" and "values" not in preview, preview
        fields = ("field", "library", "value", "file", "tracks")
        return {
            tuple(map(str, map(change.get, fields))) for change in preview["changes"]
        }

    def restart():
        """The provider of the bench reads its answers when Beets starts."""
        global worker
        save()
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(20) == 0
        worker = start()

    good = accept("Good")[2]["album_id"]
    folder = Path(get(f"albums/{good}")[1]["folders"][0])
    preview = compare(good)
    assert preview["status"] == "same", preview
    # The provider corrects a title and the year. Someone edited a file.
    new = releases[ids["Good"]]
    new |= {"year": 2001, "album": "Better"}
    new["tracks"][1]["title"] = "Moonlight"
    restart()
    first, second = sorted(folder.glob("*.flac"))
    tags = FLAC(first)
    tags["arranger"] = ""  # Not a change
    tags["composer"] = "Edited"
    tags.save()
    before = file_hashes(folder), snapshot(config / "test.db")
    preview = compare(good)
    assert rows(preview) >= {
        ("album", "dooG Unrelated", "Better", "dooG Unrelated", "[0, 1]"),
        ("year", "None", "2001", "None", "[0, 1]"),
        ("title", "Moon", "Moonlight", "Moon", "[1]"),
        ("composers", "None", "None", "Edited", "[0]"),
    }, preview["changes"]
    assert not any(change["field"] == "arrangers" for change in preview["changes"])
    assert (file_hashes(folder), snapshot(config / "test.db")) == before
    # What changed since is not written over.
    tags["composer"] = "Edited again"
    tags.save()
    assert apply(good, preview)["reason"] == "album_changed"
    assert apply(good, {"id": "x"}) == "preview_gone"
    # A crash half way leaves the rest for another preview.
    preview = compare(good)
    (config / "crash").write_text("write")
    assert apply(good, preview)["status"] == "failed"
    preview = compare(good)
    assert rows(preview) >= {
        ("album", "dooG Unrelated", "Better", "None", "[0]"),
        ("album", "dooG Unrelated", "Better", "dooG Unrelated", "[1]"),
    }, preview["changes"]
    answer = apply(good, preview)
    assert (answer["status"], answer["left"]) == ("done", []), answer
    assert FLAC(second)["title"] == ["Moonlight"] and "composer" not in FLAC(first)
    found = get(f"albums/{good}")[1]
    assert (found["title"], found["year"]) == ("Better", 2001)
    assert found["folders"] == [str(folder)]  # Files keep their names.
    assert compare(good)["status"] == "same"

    # A track that the release no longer has keeps its tags, and the other one
    # keeps the ID that the provider no longer gives.
    cut = accept("Cut")[2]["album_id"]
    releases[ids["Cut"]] |= {"year": 2002}
    releases[ids["Cut"]]["tracks"].pop()
    del releases[ids["Cut"]]["tracks"][0]["track_id"]
    restart()
    preview = compare(cut)
    assert preview["unmatched"] == [1]
    changes = [(change["field"], change["tracks"]) for change in preview["changes"]]
    assert sorted(changes) == [("tracktotal", [0]), ("year", []), ("year", [0])]
    lib = Library(str(config / "test.db"), "/music")
    _, extra = sorted(lib.get_album(cut).items(), key=lambda item: item.track)
    kept = dict(extra), extra.filepath.read_bytes()
    answer = apply(cut, preview)
    assert (answer["status"], answer["left"]) == ("done", []), answer
    assert [item.year for item in lib.items(f"album_id:{cut} track+")] == [2002, 0]
    assert lib.get_album(cut).year == 2002
    extra = lib.get_item(extra.id)
    assert (dict(extra), extra.filepath.read_bytes()) == kept
    assert compare(cut)["status"] == "same"
    catalog["releases"][ids["Cut"]] = "error"
    restart()
    assert compare(cut)["reason"] == "provider_failure"
    # Writing would also change another name of the same file.
    file = next(Path(get(f"albums/{cut}")[1]["folders"][0]).glob("*.flac"))
    os.link(file, "/music/other.flac")
    assert compare(cut) == "linked_files"
    file.unlink()
    assert compare(cut) == "files_missing" and compare(99) == "unknown_album"
    assert post(None, None, operation="retag", album=cut)[0] == 400


def delete(album, revision=None):
    """Ask to delete an album as it is now, and wait for the outcome."""
    revision = revision or get(f"albums/{album}")[1]["revision"]
    request = {"album": album, "revision": revision}
    return post(None, None, operation="delete", **request)


def deleted(key):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        report = json.loads((feed / f"{key}.json").read_bytes())
        if report["history"][-1]["status"] in ("deleted", "failed"):
            return *report["history"][-1].values(), report
        time.sleep(0.1)
    raise AssertionError("No outcome")


def deletion():
    global worker
    album = {name: accept(name)[2]["album_id"] for name in names}
    folder = {
        name: Path(get(f"albums/{album[name]}")[1]["folders"][0]) for name in names
    }
    everything = file_hashes(Path("/music"))

    def remaining(*gone):
        """The files that must survive when only these albums are deleted."""
        dirs = [folder[name].relative_to("/music") for name in gone]
        return {
            path: value
            for path, value in everything.items()
            if not any(Path(os.fsdecode(path)).is_relative_to(d) for d in dirs)
        }

    def clutter(name):
        return get(f"albums/{album[name]}")[1]["clutter"]

    # Clutter is named before it goes with the folder, unless something else has
    # to stay there. Then all of it stays, and is named afterwards.
    log = Path(os.fsdecode(bytes(folder["Gone"]) + b"/rip\xe9.txt"))
    log.write_text("log")
    (folder["Gone"] / "scans").mkdir()
    (folder["Gone"] / "scans/front.png").write_text("scan")
    old = get(f"albums/{album['Gone']}")[1]["revision"]
    assert clutter("Gone") == []
    log.rename(log.with_suffix(".log"))
    assert clutter("Gone") == ["rip\ufffd.log", "scans/front.png"]
    assert delete(album["Gone"], old) == (409, "album_changed")
    old = get(f"albums/{album['Gone']}")[1]["revision"]
    log.with_suffix(".log").write_text("another log")
    assert delete(album["Gone"], old) == (409, "album_changed")
    lib = Library(str(config / "test.db"), "/music")
    lib.add(Item(path=bytes(folder["Gone"]) + b"/scans/front.png"))  # Of another
    assert clutter("Gone") == []
    with lib.transaction() as tx:
        tx.mutate("DELETE FROM items WHERE album_id IS NULL")
    shutil.rmtree(folder["Gone"] / "scans")
    log.with_suffix(".log").rename(log)
    status, key = delete(album["Gone"])
    assert status == 202
    status, reason, _, report = deleted(key)
    assert (status, reason) == ("deleted", None), report
    assert report["left"] == [str(folder["Gone"] / "rip\ufffd.txt")]
    log.unlink()
    folder["Gone"].rmdir()
    assert file_hashes(Path("/music")) == remaining("Gone")
    assert get(f"albums/{album['Gone']}") == (404, "not_found") and albums() == 4
    # The same request again gives the same answer. A new one has nothing to delete.
    assert delete(album["Gone"], report["revision"]) == (202, key)
    assert delete(album["Gone"], "other") == (409, "unknown_album")
    # The watcher does not bring the download back.
    reports = len(jobs("Gone"))
    subprocess.run(["beet", "import", "-q", "/downloads/Gone"], check=True)
    assert albums() == 4 and len(jobs("Gone")) == reports

    # Changed since it was shown, before the request and while waiting for the lock.
    old = get(f"albums/{album['Kept']}")[1]["revision"]
    first, _ = sorted(folder["Kept"].iterdir())
    os.utime(first, ns=(1, 1))
    assert delete(album["Kept"], old) == (409, "album_changed")
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        key = delete(album["Kept"])[1]
        os.utime(first, ns=(2, 2))
    assert deleted(key)[:2] == ("failed", "album_changed")

    # Paths that Beets would delete although they are not this album's own.
    lib = Library(str(config / "test.db"), "/music")
    item = lib.get_album(album["Kept"]).items()[0]
    path = item.path
    other = lib.get_album(album["Stuck"]).items()[0].path
    Path("/music/link.flac").symlink_to("/downloads/Kept/1.flac")
    Path("/music/alias").symlink_to(folder["Stuck"])
    alias = b"/music/alias/" + os.path.basename(other)
    for foreign, expected in (
        (b"/downloads/Kept/1.flac", "outside_library"),
        (b"/music/link.flac", "outside_library"),
        (b"/music/../downloads/Kept/1.flac", "outside_library"),
        (other, "shared_files"),
        (alias, "shared_files"),
    ):
        item.path = foreign
        item.store()
        assert deleted(delete(album["Kept"])[1])[:2] == ("failed", expected)
    Path("/music/link.flac").unlink()
    Path("/music/alias").unlink()
    item.path = path
    item.store()
    mine = json.loads((feed / f"{jobs('Kept')[0]['id']}.json").read_bytes())
    fake = {**mine, "id": "f" * 32, "source": str(folder["Kept"]), "covers": []}
    fake["folders"] = []
    (feed / f"{'f' * 32}.json").write_text(json.dumps(fake))
    assert deleted(delete(album["Kept"])[1])[:2] == ("failed", "source_in_library")
    # The same for a download among the clutter.
    scans = folder["Kept"] / "scans"
    scans.mkdir()
    (scans / "1.flac").write_text("download")
    fake["source"] = str(scans)
    (feed / f"{'f' * 32}.json").write_text(json.dumps(fake))
    assert clutter("Kept") == ["scans/1.flac"]
    assert deleted(delete(album["Kept"])[1])[:2] == ("failed", "source_in_library")
    shutil.rmtree(scans)
    (feed / f"{'f' * 32}.json").unlink()
    folder["Kept"].chmod(0o500)
    assert deleted(delete(album["Kept"])[1])[:2] == ("failed", "not_writable")
    folder["Kept"].chmod(0o700)
    assert file_hashes(Path("/music")) == remaining("Gone") and albums() == 4

    # Another program reads the library for longer than Beets would wait. No file
    # goes before it is done, even if the worker's process does not survive.
    with closing(sqlite3.connect(config / "test.db")) as busy:
        busy.execute("BEGIN")
        busy.execute("SELECT id FROM albums").fetchone()
        key = delete(album["Kept"])[1]
        time.sleep(8)
        report = json.loads((feed / f"{key}.json").read_bytes())
        assert report["history"][-1]["status"] == "deleting"
        assert file_hashes(Path("/music")) == remaining("Gone")
        subprocess.run(["pkill", "-KILL", "-f", f"run {key}"], check=True)
        assert deleted(key)[:2] == ("failed", "nothing_deleted")

    # Killed or failed halfway. The album stays listed, so it can be deleted again.
    # Its clutter goes with the last track.
    for name in ("Killed", "Halted"):
        (folder[name] / "origin.yaml").write_text("origin")
        assert clutter(name) == ["origin.yaml"]
    for name, how in (("Killed", "removed"), ("Stuck", "raise"), ("Halted", "both")):
        plan.write_text("removed both" if how == "both" else how)
        key = delete(album[name])[1]
        if how == "both":
            assert worker.wait(20) == -signal.SIGKILL
            worker = start()
        status, reason, _, report = deleted(key)
        assert (status, reason) == ("failed", "partial_delete"), report
        assert len(report["left"]) == 1
        found = get(f"albums/{album[name]}")[1]
        assert [t["size"] is None for t in found["items"]] == [True, False]
        status, _, _, report = deleted(delete(album[name])[1])
        assert status == "deleted" and not report["left"]
        assert not folder[name].exists()
    assert file_hashes(Path("/music")) == remaining("Gone", "Killed", "Stuck", "Halted")

    with closing(sqlite3.connect(config / "test.db")) as busy:
        busy.execute("BEGIN")
        busy.execute("SELECT id FROM albums").fetchone()
        key = delete(album["Kept"])[1]
        time.sleep(8)
    # Finished, but another album took the ID before a new worker could look.
    path = feed / f"{key}.json"
    report = deleted(key)[3]
    assert report["history"][-1]["status"] == "deleted" and albums() == 0
    lib.add_album([Item(album="Later", path=b"/music/later.flac")])
    reused = lib.albums().get()
    del report["history"][-1]
    report |= {"album_id": reused.id, "added": 1, "files": [b"/music/no".hex()]}
    path.write_text(json.dumps(report))
    worker.kill()
    worker.wait()
    worker = start()
    assert deleted(key)[0] == "deleted" and albums() == 1
    # Nor does that album count as the one this download once became.
    with closing(sqlite3.connect(config / "test.db")) as db, db:
        db.execute("UPDATE items SET album_id = ?", [album["Kept"]])
        new = [album["Kept"], ids["Kept"], time.time()]
        db.execute("UPDATE albums SET id = ?, mb_albumid = ?, added = ?", new)
    subprocess.run(["beet", "import", "-q", "-I", "/downloads/Kept"], check=True)
    assert accept("Kept")[0] == "imported" and albums() == 2

    # A request nobody started is not carried out after a restart.
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        key = delete(album["Kept"])[1]
        worker.kill()
        worker.wait()
    worker = start()
    assert deleted(key)[:2] == ("failed", "interrupted") and albums() == 2
    for bad in ("1", True, None):
        assert delete(bad, "x") == (400, "invalid_request")


def replacing():
    global worker
    lib = Library(str(config / "test.db"), "/music")
    settings = (config / "config.yaml").read_text()

    def state():
        return snapshot(config / "test.db", Path("/music"))

    def folder(album):
        return Path(get(f"albums/{album}")[1]["folders"][0])

    def shown(album):
        return {"album": album, "revision": get(f"albums/{album}")[1]["revision"]}

    def again(name, existing):
        """Answer the duplicate that this download was last reported as."""
        status, attempt = post(jobs(name)[-1]["id"], ids[name], existing=existing)
        assert status == 202, attempt
        return outcome(attempt)

    def removal(name):
        """The deletion that follows an import. It is only recorded afterwards."""
        deadline = time.monotonic() + 5
        while "removal" not in jobs(name)[-1]:
            assert time.monotonic() < deadline
            time.sleep(0.1)
        return deleted(jobs(name)[-1]["removal"])

    old = accept("Old")[2]["album_id"]
    Path("/downloads/art.jpg").write_bytes(b"\xff\xd8\xffold")
    album = lib.get_album(old)
    album.set_art(b"/downloads/art.jpg")
    album.store()
    Path("/downloads/art.jpg").unlink()

    status, _, job = accept("Both")
    assert status == "duplicate" and job["duplicates"] == [old] and job["content"]
    status, found = get("files/" + job["id"])
    assert status == 200 and found["size"] > 0
    facts = [(t["file"], t["format"], t["bitdepth"]) for t in found["items"]]
    assert facts == [("1.flac", "FLAC", 16), ("2.flac", "FLAC", 16)]
    assert get("files/" + "0" * 32) == (404, "not_found")
    key, release = job["id"], ids["Both"]
    assert post(key, release) == (409, "not_reviewable")
    other = {"album": 99, "revision": "x"}
    assert post(key, release, existing=other) == (409, "unknown_album")
    for bad in ("replace", {"album": old}, {"album": "1", "revision": "x"}, 1):
        assert post(key, release, existing=bad) == (400, "invalid_request")
    assert post(key, None, existing="keep") == (400, "invalid_request")

    # Nothing may be copied into the folder of the old album, cover included.
    before = state()
    (config / "config.yaml").write_text(
        settings + "paths: {default: $albumartist/$album/$track $title}\n"
    )
    assert again("Both", "keep")[:2] == ("duplicate", "same_folder")
    assert again("Both", shown(old))[:2] == ("duplicate", "same_folder")
    # A later stage moves the album into that folder after the first check.
    (config / "plugins/late.py").write_text("""
from beets.plugins import BeetsPlugin
class LatePlugin(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.import_stages = [self.stage]
    def stage(self, session, task):
        for item in task.imported_items():
            item["place"] = ""
            item.store()
""")
    (config / "config.yaml").write_text(
        settings.replace("inbox worker", "inbox worker late")
        + "paths: {default: '$albumartist/$album%ifdef{place,$place, new}/$title'}\n"
    )
    assert again("Both", "keep")[:2] == ("duplicate", "same_folder")
    assert state() == before and jobs("Both")[-1]["duplicates"] == [old]
    (config / "config.yaml").write_text(settings)
    status, _, job = again("Both", "keep")
    both = job["album_id"]
    assert status == "imported" and job["duplicates"] == [] and "removal" not in job
    assert albums() == 2 and folder(both) != folder(old)
    kept = file_hashes(folder(old))

    # Replacing needs the album as it was shown, and one that can be deleted.
    assert accept("Swap")[2]["duplicates"] == [old, both]
    before = state()
    stale = {**shown(old), "revision": "x"}
    assert again("Swap", stale)[:2] == ("duplicate", "album_changed")
    folder(old).chmod(0o500)
    assert again("Swap", shown(old))[:2] == ("duplicate", "not_writable")
    folder(old).chmod(0o700)
    assert state() == before and file_hashes(folder(old)) == kept

    # Interrupted, or copied wrongly. The old album is untouched.
    target = shown(old)
    for how in ("copy", "files truncate", "files both"):
        if jobs("Killed")[-1]["history"][-1]["status"] != "duplicate":
            assert accept("Killed")[0] == "duplicate"
        plan.write_text(how)
        status, attempt = post(jobs("Killed")[-1]["id"], ids["Killed"], existing=target)
        assert status == 202
        if how == "files both":
            assert worker.wait(20) == -signal.SIGKILL
            worker = start()
        status, reason, job = outcome(attempt)
        time.sleep(1)
        assert "removal" not in jobs("Killed")[-1] and albums() == 3
        assert shown(old) == target and file_hashes(folder(old)) == kept
        if how == "files both":
            assert (status, reason) == ("imported", "recovered")
            continue
        assert (status, reason) == ("failed", "partial_import")
        [broken] = job["duplicates"]
        subprocess.run(["beet", "remove", "-f", "-a", f"id:{broken}"], check=True)
        for path in Path("/music").rglob(f"*[[]{broken}[]]/*.flac"):
            path.unlink()

    # The deletion of the old album fails halfway. The new one is complete.
    # The user has not seen the album that arrived since, so asks once more.
    assert again("Swap", target)[:2] == ("duplicate", "duplicate")
    assert len(jobs("Swap")[-1]["duplicates"]) == 3
    plan.write_text("raise")
    status, _, job = again("Swap", target)
    assert status == "imported" and job["duplicates"] == []
    status, reason, _, report = removal("Swap")
    assert (status, reason) == ("failed", "partial_delete"), report
    assert report["replaced_by"] == shown(job["album_id"])
    assert all(t["size"] for t in get(f"albums/{job['album_id']}")[1]["items"])
    assert deleted(delete(old)[1])[0] == "deleted"

    # A replacement that went well.
    assert both in accept("Late")[2]["duplicates"]
    gone, count = folder(both), albums()
    status, _, job = again("Late", shown(both))
    assert status == "imported" and removal("Late")[0] == "deleted"
    assert not gone.exists() and albums() == count
    assert all(t["size"] for t in get(f"albums/{job['album_id']}")[1]["items"])

    # The new album went before the old one was deleted, and another took its ID.
    last = shown(job["album_id"])
    swap = {**shown(jobs("Swap")[-1]["album_id"]), "revision": "x"}
    report = {**report, "id": "delete-" + "a" * 32, "replaced_by": swap}
    report |= {"album_id": last["album"], "revision": last["revision"]}
    report["history"] = [
        {"status": "queued", "reason": None, "at": datetime.now(UTC).isoformat()}
    ]
    (feed / f"{report['id']}.json").write_text(json.dumps(report))
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run(
            ["beet", "worker", "--run", report["id"]],
            env={**os.environ, "BEETS_UI_LOCK_FD": str(lock.fileno())},
            pass_fds=[lock.fileno()],
            check=True,
        )
    assert deleted(report["id"])[:2] == ("failed", "replacement_missing")
    assert shown(last["album"]) == last

    # A duplicate that the watcher skipped can be answered as well.
    status, attempt = post(jobs("Auto")[-1]["id"], None, operation="as-is")
    first = outcome(attempt)[2]["album_id"]
    shutil.copytree("/downloads/Auto", "/downloads/Auto2")
    catalog["search"] |= {"Auto": [ids["Auto"]], "Auto2": [ids["Auto"]]}
    save()
    (config / "skip.yaml").write_text("import: {duplicate_action: skip}")
    skip = ["beet", "-c", "/config/skip.yaml", "import", "-q", "/downloads/Auto2"]
    subprocess.run(skip, check=True)
    job = jobs("Auto2")[-1]
    assert job["duplicates"] == [first] and job["release_id"] == ids["Auto"]
    status, attempt = post(job["id"], ids["Auto"], existing=shown(first))
    assert outcome(attempt)[0] == "imported" and removal("Auto2")[0] == "deleted"
    shutil.rmtree("/downloads/Auto2")


def missing():
    """The downloads arrive below while no watcher runs. Only Seen came before."""
    global worker
    root = Path("/downloads")

    def arrived(name, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if found := jobs(name):
                return found[-1]
            time.sleep(0.1)
        return None

    assert accept("Seen")[0] == "imported"
    # None of these is a missed album.
    (root / "Notes").mkdir()
    (root / "Notes/readme.txt").write_text("no audio")
    (root / "Broken").mkdir()
    (root / "Broken/1.flac").write_bytes(b"damaged")
    (root / "loose.flac").write_bytes((root / "Seen/1.flac").read_bytes())
    (root / "Link").symlink_to(root / "Seen")

    # The watcher is importing, so wait. It could have this one.
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        source("Alone")
        assert not arrived("Alone", 7)
    job = arrived("Alone")
    assert job["history"][-1]["status"] == "needs_review"
    assert job["history"][-1]["reason"] == "missed" and job["title"] == "Alone"
    assert not job.get("content") and albums() == 1
    assert post(job["id"], ids["Alone"]) == (409, "not_reviewable")

    # Sibling discs are one album. Another copy names the album it resembles.
    source("Pair")
    for n in (1, 2):
        (root / f"Pair CD{n}").mkdir()
        (root / f"Pair/{n}.flac").rename(root / f"Pair CD{n}/{n}.flac")
    (root / "Pair").rmdir()
    catalog["search"] |= {"Pair CD1": [ids["Pair"]], "Again": [ids["Seen"]]}
    save()
    job = arrived("Pair CD1")
    assert [Path(f).name for f in job["folders"]] == ["Pair CD1", "Pair CD2"]
    shutil.copytree(root / "Pair CD2", root / "Pair CD3")  # Lands later
    deadline = time.monotonic() + 20
    while len(jobs("Pair CD1")) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert len(jobs("Pair CD1")[-1]["folders"]) == 3
    shutil.copytree(root / "Seen", root / "Again")
    for path in (root / "Again").glob("*.flac"):
        tags = FLAC(path)
        tags["musicbrainz_albumid"] = ids["Seen"]
        tags.save()
    job = arrived("Again")
    assert job["history"][-1]["reason"] == "possible_match" and job["duplicates"]

    # One that still grows is left alone, whatever its file times say.
    source("Fresh")
    for _ in range(12):
        with (root / "Fresh/log.txt").open("a") as log:
            log.write("more")
        os.utime(root / "Fresh/log.txt", (1, 1))
        (root / "Fresh/part").touch()
        (root / "Fresh/part").unlink()
        time.sleep(0.5)
        assert not jobs("Fresh")
    assert arrived("Fresh")

    # Beets took this one without a report, so only its history knows.
    (config / "plain.yaml").write_text(
        "plugins: musicbrainz offline\n"
        "import: {quiet_fallback: asis, move: no, copy: yes, delete: no}\n"
    )
    with open(config / "lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        source("Busy")
        subprocess.run(
            ["beet", "-c", "/config/plain.yaml", "import", "-q", "/downloads/Busy"],
            check=True,
        )
    assert not arrived("Busy", 8) and albums() == 2

    # Reported once, also after a restart. Then it is matched like any other.
    worker.kill()
    worker.wait()
    worker = start()
    time.sleep(5)
    names = ("Seen", "Alone", "Pair CD1", "Pair CD2", "Again", "Fresh")
    assert [len(jobs(name)) for name in names] == [2, 1, 2, 0, 1, 1]
    for name in ("Notes", "Broken", "Link", "downloads", "loose.flac"):
        assert not jobs(name)
    status, reason, _ = retry(jobs("Alone")[-1]["id"])
    assert (status, reason) == ("needs_review", "weak")
    status, _, job = accept("Alone")
    assert status == "imported" and albums() == 3

    # Deleting an import lets the user match its download again.
    done = job["id"]
    assert post(done, None) == (409, "not_retryable")
    assert deleted(delete(job["album_id"])[1])[0] == "deleted"
    status, _, job = retry(done)
    assert status == "needs_review" and "album_id" not in job and albums() == 2
    assert accept("Alone")[0] == "imported" and albums() == 3

    # The watcher's import died while matching, and while copying.
    (config / "copy.yaml").write_text("import: {move: no, copy: yes, delete: no}")
    releases[ids["Half"]] = release("Half")
    catalog["search"]["Half"] = [ids["Half"]]
    save()
    for name, how in (("Dead", "choice"), ("Half", "copy")):
        source(name)
        plan.write_text(how)
        command = ["beet", "-c", "/config/copy.yaml", "import", "-q"]
        died = subprocess.run([*command, f"/downloads/{name}"], check=False)
        assert died.returncode == -signal.SIGKILL
    assert jobs("Dead")[-1]["history"][-1]["status"] == "matching"
    status, reason, _ = outcome(jobs("Dead")[-1]["id"])
    assert (status, reason) == ("failed", "interrupted")
    status, reason, job = outcome(jobs("Half")[-1]["id"])
    assert (status, reason) == ("failed", "partial_import") and job["duplicates"]
    assert retry(jobs("Dead")[-1]["id"])[:2] == ("needs_review", "weak")
    for path in root.iterdir():
        if path.name != "Seen":
            path.unlink() if path.is_symlink() or path.is_file() else shutil.rmtree(
                path
            )


def pausing():
    global worker

    def free():
        with open(config / "lock", "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        return True

    def becomes(wanted):
        deadline = time.monotonic() + 10
        while free() != wanted:
            assert time.monotonic() < deadline
            time.sleep(0.1)

    assert post("x", None, operation="pause", paused="no") == (400, "invalid_request")
    with open(config / "lock", "rb") as lock:  # An import that is running goes on.
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert get("pause")[1]["held"] is False
        assert post("x", None, operation="pause", paused=True) == (202, None)
        time.sleep(1)
        assert get("pause")[1]["held"] is False
    becomes(False)
    answer = {"held": True, "version": version("beets-ui-worker"), "watch": None}
    assert get("pause")[1] == answer

    # Requests still run. Retries, and reports of what waits for the watcher, do not.
    assert accept("Good")[0] == "imported" and not free()
    catalog["search"]["Later"] = [ids["Later"], spare]
    save()
    # The user ignores one that failed meanwhile. It must not run on resuming.
    source("Quiet")
    catalog["search"]["Quiet"] = "error"
    save()
    subprocess.run(["beet", "import", "-q", "/downloads/Quiet"], check=True)
    while "retry_at" not in jobs("Quiet")[-1]:
        time.sleep(0.2)
        post("x", None, operation="pause", paused=True)
    assert hold(jobs("Quiet")[-1]["id"], {"until": None}) == (202, None)
    source("New")
    time.sleep(11)  # Past the retry, and the age of a missed download
    assert len(jobs("Later")) == 1 and not jobs("New") and not free()

    worker.kill()
    worker.wait()
    worker = start()
    becomes(False)
    assert post("x", None, operation="pause", paused=False) == (202, None)
    becomes(True)
    deadline = time.monotonic() + 20
    while not (len(jobs("Later")) == 2 and jobs("New")):
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert outcome(jobs("Later")[-1]["id"])[0] == "needs_review"
    assert len(jobs("Quiet")) == 1
    for name in ("New", "Quiet"):
        shutil.rmtree(f"/downloads/{name}")


def lone(disc, *options):
    """What a watcher reports when it takes one disc at a time."""
    subprocess.run(
        ["beet", *options, "import", "-q", "-I", f"/downloads/{disc}"], check=True
    )
    return jobs(Path(disc).name)[-1]


def layouts():
    # Audio below a disc folder, and a disc folder without any.
    # Taken alone, such a disc still belongs to the album.
    reviewed = jobs("Nest CD1")[-1]
    inner = lone("Nest CD2/FLAC")
    assert inner["source"].endswith("CD2/FLAC") and not inner["content"]
    assert retry(inner["id"])[2]["folders"] == reviewed["folders"]
    assert accept("Nest CD1", "Nest")[0] == "imported"
    assert retry(lone("Nest CD2/FLAC")["id"])[0] == "duplicate" and albums() == 1
    assert accept("Empty CD1", "Empty")[0] == "imported"
    status, reason, job = retry(lone("Left CD2")["id"])
    assert (status, reason) == ("needs_review", "weak") and job["content"]
    assert accept("Left CD1", "Left")[0] == "imported" and albums() == 3

    # Beets takes the first disc for a release of its own. The other one must not
    # bring it in again.
    second = lone("Double CD2")["id"]
    single = release("Double")
    single["tracks"] = single["tracks"][:1]
    releases[spare] = single
    catalog["search"]["Double CD1"] = [spare]
    save()
    (config / "copy.yaml").write_text("import: {move: no, copy: yes, delete: no}")
    first = lone("Double CD1", "-c", "/config/copy.yaml")
    assert first["history"][-1]["status"] == "imported" and albums() == 4
    status, _, job = retry(second)
    assert status == "duplicate" and job["duplicates"] == [first["album_id"]]

    # Years are not disc numbers.
    for year in (1991, 2011):
        job = lone(f"Edition [CD] ({year})")
        assert len(job["folders"]) == 1 and job["content"]
        status, _, job = retry(job["id"])
        assert status == "needs_review" and len(job["folders"]) == 1

    # A lone disc waits for the user, as the others may have a review.
    catalog["search"]["Empty CD2"] = "error"
    save()
    failed = lone("Empty CD2")
    assert failed["history"][-1]["reason"] == "provider_failure"
    retry(jobs("Edition [CD] (1991)")[-1]["id"])
    time.sleep(1)
    assert jobs("Empty CD2")[-1] == failed


def siblings():
    def names_of(job):
        return [Path(folder).name for folder in job["folders"]]

    # Beets joined them, given the folder above.
    both = jobs("Siblings CD1")[-1]
    assert names_of(both) == ["Siblings CD1", "Siblings CD2"] and both["content"]
    second = lone("Siblings CD2")
    assert names_of(second) == ["Siblings CD2"] and not second["content"]
    assert post(second["id"], ids["Siblings"]) == (409, "not_reviewable")

    # From either disc, a new match brings them together again.
    status, reason, job = retry(second["id"])
    assert (status, reason) == ("needs_review", "weak") and job["whole"]
    assert job["source"] == both["source"] and names_of(job) == names_of(both)
    mapping = job["candidates"][0]["mapping"]
    assert {(t["file"], t["target"]) for t in mapping} == {
        ("Siblings CD1/01.flac", "Sun"),
        ("Siblings CD2/01.flac", "Moon"),
    }
    assert post(both["id"], ids["Siblings"]) == (409, "superseded")

    # A change in any disc counts, and so does another disc.
    extra = Path("/downloads/Siblings CD2/notes.txt")
    extra.write_text("new")
    assert accept("Siblings CD1", "Siblings")[:2] == ("needs_review", "source_changed")
    extra.unlink()
    third = Path("/downloads/Siblings CD3")
    assert retry(jobs("Siblings CD1")[-1]["id"])[0] == "needs_review"
    third.mkdir()
    assert accept("Siblings CD1", "Siblings")[:2] == ("needs_review", "source_changed")
    third.rmdir()
    assert retry(jobs("Siblings CD1")[-1]["id"])[0] == "needs_review"
    status, _, job = accept("Siblings CD1", "Siblings")
    assert status == "imported" and albums() == 1
    assert len(list(Path("/music").rglob("*.flac"))) == 2

    # The watcher does not take the discs again. If told to, neither disc can
    # bring the album in twice.
    count = len(jobs("Siblings CD1")) + len(jobs("Siblings CD2"))
    for n in (1, 2):
        subprocess.run(
            ["beet", "import", "-q", f"/downloads/Siblings CD{n}"], check=True
        )
    assert len(jobs("Siblings CD1")) + len(jobs("Siblings CD2")) == count
    again = retry(lone("Siblings CD2")["id"])
    assert again[0] == "duplicate" and again[2]["duplicates"] == [job["album_id"]]

    # Interrupted between the discs. The leftovers name the second one.
    plan.write_text("copy")
    status, attempt = post(jobs("Cut CD1")[-1]["id"], None, operation="as-is")
    assert status == 202 and outcome(attempt)[:2] == ("failed", "partial_import")
    assert retry(lone("Cut CD2")["id"])[:2] == ("failed", "partial_import")
    assert albums() == 2


def retries():
    down = jobs("Down")[-1]
    assert down["history"][-1]["reason"] == "provider_failure"
    assert retry(down["id"])[:2] == ("failed", "provider_failure")
    catalog["search"] |= {
        "Down": [ids["Down"], spare],
        "Strong": [ids["Strong"]],
    }
    save()
    again = jobs("Down")[-1]["id"]
    status, reason, job = retry(again)
    assert (status, reason) == ("needs_review", "weak") and len(job["candidates"]) == 2
    assert post(again, None) == (202, job["id"])
    assert post(again, ids["Down"]) == (409, "already_decided")
    assert post(down["id"], None)[0] == 202  # Repeats its first answer
    assert accept("Down")[0] == "imported"
    assert post(jobs("Down")[-1]["id"], None) == (409, "not_retryable")

    # A strong match still waits for the user.
    count = albums()
    status, reason, job = retry(jobs("Strong")[-1]["id"])
    assert (status, reason) == ("needs_review", "strong_match") and albums() == count
    assert job["recommendation"] == "strong" and accept("Strong")[0] == "imported"

    # Load a release that no search found, then import it like any other.
    first = jobs("Linked")[-1]["id"]
    assert post(first, "12345", operation="retry") == (400, "invalid_request")
    status, reason, job = retry(first, str(UUID(int=77)))
    assert (status, reason) == ("needs_review", "release_missing")
    outage, releases[spare] = releases[spare], "error"
    save()
    assert retry(job["id"], spare)[:2] == ("failed", "provider_failure")
    releases[spare] = outage
    save()
    count = albums()
    last = jobs("Linked")[-1]["id"]
    status, reason, job = retry(last, ids["Linked"])
    assert (status, reason) == ("needs_review", "release_loaded")
    assert post(last, None) == (409, "already_decided") and albums() == count
    [found] = job["candidates"]
    assert found["release_id"] == ids["Linked"] and len(found["missing"]) == 1
    assert job["release_id"] is None and job["decision"] is None
    assert accept("Linked")[0] == "imported" and albums() == count + 1

    # Discs under one folder are one source.
    _, reason, job = retry(jobs("Discs")[-1]["id"])
    assert reason == "weak"
    mapping = job["candidates"][0]["mapping"]
    assert {(t["file"], t["target"]) for t in mapping} == {
        ("CD1/01.flac", "Sun"),
        ("CD2/01.flac", "Moon"),
    }
    assert accept("Discs")[0] == "imported"

    # Both copies are in the library but one is damaged. Neither a new match nor
    # another release may import the same download beside it.
    plan.write_text("files truncate")
    status, reason, job = accept("Broken")
    assert (status, reason) == ("failed", "partial_import")
    again = retry(jobs("Broken")[-1]["id"])
    assert again[:2] == ("failed", "partial_import")
    assert again[2]["duplicates"] == job["duplicates"]
    assert post(again[2]["id"], spare) == (409, "unknown_release")

    # A skip from before the observer, known only from the watcher's log.
    for path in feed.glob("*.json"):
        if path.stat().st_size and b"/Skipped" in path.read_bytes():
            path.unlink()
    (config / "skips").write_text(
        "skip /downloads/Skipped\nskip /downloads/Missing\n"
        "skip /downloads/Boxed; /downloads/Boxed/CD1; /downloads/Boxed/CD2\n"
    )
    subprocess.run(
        ["beet", "inbox-snapshot", "--skip-log", "/config/skips"], check=True
    )
    skips = json.loads((feed / "library.json").read_bytes())["skips"]
    old = {Path(s["source"]).name: s["id"] for s in skips}
    assert post(old["Skipped"], ids["Skipped"]) == (409, "not_reviewable")
    assert "Boxed" in old
    assert retry(old["Missing"])[:2] == ("needs_review", "source_missing")
    assert retry(old["Skipped"])[1] == "weak" and accept("Skipped")[0] == "imported"


def watching():
    global worker, downloads

    def state():
        return get("pause")[1]["watch"]

    def until(check):
        deadline = time.monotonic() + 20
        while not (found := check()):
            assert time.monotonic() < deadline
            time.sleep(0.1)
        return found

    def last(name):
        """The attempt that a download ended with, or None while it is under way."""
        job = (jobs(name) or [None])[-1]
        final = ("needs_review", "duplicate", "failed", "imported")
        return job and job["history"][-1]["status"] in final and job

    def result(name):
        job = until(lambda: last(name))
        return job["history"][-1]["status"], job["history"][-1]["reason"], job

    root, link = Path("/downloads"), config / "in"

    def mount(folder):
        link.unlink(missing_ok=True)
        if folder:
            link.symlink_to(folder)

    def announce(folder, token="limited"):
        """What the script of a download client sends."""
        (config / "header").write_text(f"Authorization: Bearer {token}")
        command = ["curl", "-sS", "-w", "\n%{http_code}", "-H", "@/config/header"]
        command += ["--data-urlencode", f"folder={link / folder}"]
        answer = subprocess.run(
            [*command, "http://127.0.0.1:8338/import"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        body, status = answer.rsplit("\n", 1)
        body = json.loads(body)
        return int(status), body.get("error") or body["attempt"]

    # An empty folder can be a disk that is not mounted, so nothing counts as old.
    source("Old")
    source("Disc CD1")
    assert until(state) == {"error": "empty", "folder": str(link)}
    assert not (feed / "watched").exists()
    # What is there first is only reported, also once its disk was gone for a while.
    mount(root)
    until(lambda: state() == {"error": None})
    mount(None)
    assert until(lambda: state()["error"] == "missing" and state())["at"]
    mount(config / "empty")
    until(lambda: state() == {"error": None})
    time.sleep(2)
    mount(root)
    # So is a new disc of such an album.
    for name in ("Old", "Disc CD1"):
        assert result(name)[:2] == ("needs_review", "missed"), name
    source("Disc CD2")
    disc = until(lambda: len(jobs("Disc CD1")) == 2 and last("Disc CD1"))
    assert disc["history"][-1]["reason"] == "missed" and len(disc["covers"]) == 2

    # A new one is imported, however old its files are. It waits for one more file.
    source("New")
    for path in (root / "New").iterdir():
        os.utime(path, (1, 1))
    source("Named")
    (root / "Named/origin.yaml").write_text("Artist: Artist")

    def waited(job):
        steps = [step["status"] for step in job["history"]]
        assert steps == ["waiting", "queued", "matching", "importing", "imported"]
        at = [datetime.fromisoformat(step["at"]) for step in job["history"]]
        return (at[1] - at[0]).total_seconds()

    status, _, job = result("New")
    assert status == "imported" and job["decision"] == "automatic"
    assert waited(job) >= 5 and waited(result("Named")[2]) < 4
    new = job

    # Anything but a strong match waits. A failed lookup is repeated.
    for name in ("Weak", "Down"):
        source(name)
    assert result("Weak")[:2] == ("needs_review", "weak")
    until(lambda: last("Down"))
    catalog["search"]["Down"] = [ids["Down"]]
    save()
    until(lambda: len(jobs("Down")) == 2 and last("Down"))
    assert result("Down")[2]["decision"] == "automatic"

    source("Grows")
    for _ in range(8):
        with (root / "Grows/log.txt").open("a") as log:
            log.write("more")
        os.utime(root / "Grows/log.txt", (1, 1))
        time.sleep(0.4)
        assert not jobs("Grows")
    assert result("Grows")[0] == "imported"

    # A client says it is done, so nothing waits for the file or for quiet.
    source("Sooner")
    assert announce("Sooner")[0] == 202
    assert waited(result("Sooner")[2]) < 3 and len(jobs("Sooner")) == 1

    # Shown during a pause, and imported after it.
    assert post("x", None, operation="pause", paused=True) == (202, None)
    source("Paused")
    until(lambda: jobs("Paused"))
    time.sleep(7)
    assert [s["status"] for s in jobs("Paused")[-1]["history"]] == ["waiting"]
    assert post("x", None, operation="pause", paused=False) == (202, None)
    assert result("Paused")[0] == "imported"

    # One that landed while the worker was down, and one whose import died with it.
    # What was deleted since does not come back.
    assert deleted(delete(new["album_id"])[1])[0] == "deleted"
    count = albums()
    plan.write_text("start both")
    source("Killed")
    assert worker.wait(20) == -signal.SIGKILL
    source("Later")
    worker = start()
    assert result("Later")[0] == "imported"
    until(lambda: len(jobs("Killed")) == 2 and last("Killed"))
    assert result("Killed")[0] == "imported" and albums() == count + 2
    assert [len(jobs(name)) for name in ("Old", "New", "Weak")] == [1, 1, 1]

    # Turned off, it forgets what it knew. The next start begins anew.
    worker.send_signal(signal.SIGTERM)
    assert worker.wait(20) == 0
    text = (config / "config.yaml").read_text()
    (config / "config.yaml").write_text(text.replace("watch: yes", "watch: no"))
    worker = start()
    assert state() is None and not (feed / "watched").exists()
    source("Off")
    assert result("Off")[:2] == ("needs_review", "missed")

    # Announcing works without it, for new albums in the download folders only.
    assert announce("Off") == (200, None)
    assert announce("Nowhere") == (409, "no_folder")
    assert announce("Off/1.flac") == (409, "no_folder")
    for folder in ("", "..", "../plugins", "/music"):
        assert announce(folder) == (409, "outside_downloads"), folder
    (link / "way").symlink_to("/music")
    assert announce("way") == (409, "outside_downloads")
    (link / "way").unlink()
    assert announce("Off", "wrong") == (401, "unauthorized")
    limited = {"token": "limited", "operation": "delete", "album": 1, "revision": "x"}
    assert post(None, None, **limited) == (401, "unauthorized")
    source("Told é+&")
    status, attempt = announce("Told é+&")
    assert status == 202
    assert outcome(attempt)[0] == "imported"
    assert announce("Told é+&") == (200, None)
    # A download can hold several albums.
    (root / "Box").mkdir()
    for name in ("One", "Two"):
        source(name)
        (root / name).rename(root / "Box" / name)
    assert announce("Box")[0] == 202
    assert [result(name)[0] for name in ("One", "Two")] == ["imported"] * 2
    # One announced during a pause is not forgotten when the worker stops.
    assert post("x", None, operation="pause", paused=True) == (202, None)
    source("Wait")
    # Nobody said that what takes the place of another is finished.
    source("Trade")
    assert announce("Trade")[0] == 202
    for path in (root / "Trade").glob("*.flac"):
        tags = FLAC(path)
        tags["comment"] = "Another" * 2000
        tags.save()
    status, attempt = announce("Wait")
    assert status == 202 and announce("Wait") == (202, attempt)
    worker.send_signal(signal.SIGTERM)
    assert worker.wait(20) == 0
    worker = start()
    time.sleep(3)
    assert [s["status"] for s in jobs("Wait")[-1]["history"]] == ["waiting"]
    assert post("x", None, operation="pause", paused=False) == (202, None)
    assert outcome(attempt)[0] == "imported"
    assert result("Trade")[:2] == ("needs_review", "source_changed")
    downloads = {
        path: value
        for path, value in file_hashes(root).items()
        if path.name != "log.txt" or path.parent.name == "Grows"
    }
    assert {path.parent.name for path in downloads} == {*names}


plan = config / "crash"
worker = start()
{
    "requests": requests,
    "changes": changes,
    "crashes": crashes,
    "restarts": restarts,
    "plugins": with_plugins,
    "providers": providers,
    "retries": retries,
    "as_is": without_a_release,
    "automatic": automatic,
    "discs": siblings,
    "layouts": layouts,
    "library": browsing,
    "scan": scanning,
    "repair": repairing,
    "refresh": refreshing,
    "delete": deletion,
    "replace": replacing,
    "missed": missing,
    "pause": pausing,
    "watch": watching,
}[part]()
worker.send_signal(signal.SIGTERM)
assert worker.wait(20) == 0
assert file_hashes(Path("/downloads")) == downloads, "an import changed a download"
print("Worker checks passed")
