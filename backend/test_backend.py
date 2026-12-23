import asyncio
import json
from datetime import UTC, datetime, timedelta
from functools import partial

import http_ece
import httpx2
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import HTTPException
from py_vapid.utils import b64urlencode
from pydantic_core import to_jsonable_python

from .app import app
from .push import Push, topic
from .state import Decision, Job, Removal, Store, holds, state, triage
from .worker import Worker


def test_replay_and_restart(tmp_path):
    feed = tmp_path / "feed"
    feed.mkdir()
    db = tmp_path / "app.sqlite"
    report = feed / "first.json"
    job = {"id": "first", "source": "/downloads/A", "history": [{"status": "matching"}]}
    report.write_text(json.dumps(job))
    store = Store(db, feed)
    store.poll()
    job["history"].append({"status": "needs_review", "reason": "weak"})
    report.write_text(json.dumps(job))
    store.poll()
    store.poll()
    store.db.close()
    # The producer may be offline, or a later report may be invalid.
    report.write_text(json.dumps({**job, "history": [{"status": "imported"}]}))
    recovered = Store(db, feed)
    recovered.poll()
    assert recovered.data["health"]["errors"] == 1
    [row] = recovered.data["jobs"]
    assert row["status"] == "needs_review" and row["album_id"] is None
    assert len(row["history"]) == 2
    recovered.db.close()


@pytest.fixture
async def client(monkeypatch, tmp_path):
    monkeypatch.setenv("BEETS_UI_DB", str(tmp_path / "db"))

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as api:
        yield api


@pytest.mark.anyio
async def test_snapshot_is_not_an_import_receipt(tmp_path, monkeypatch, client):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    at = "2026-01-02T00:00:00Z"
    skip = {
        "id": "skip",
        "source": "A",
        "history": [{"status": "needs_review", "reason": "possible_match"}],
        "duplicates": [3],
    }
    (tmp_path / "library.json").write_text(
        json.dumps({"at": at, "albums": [{"id": 3, "added": at}], "skips": [skip]})
    )
    art = tmp_path / "art"
    art.mkdir()
    name = "a" * 64 + ".jpg"
    (art / name).write_bytes(b"image")
    bad = "b" * 64 + ".jpg"
    (art / bad).symlink_to(tmp_path / "db")
    async with app.router.lifespan_context(app):
        data = (await client.get("/api/state")).json()
        assert data["albums"][0]["id"] == 3
        [row] = data["jobs"]
        assert row["status"] == "needs_review" and row["current"]
        assert (await client.get("/api/art/" + name)).content == b"image"
        assert (await client.get("/api/art/" + bad)).status_code == 404
        assert (await client.post("/api/state")).status_code == 405


@pytest.mark.anyio
async def test_demo_is_isolated(monkeypatch, tmp_path, client):
    monkeypatch.setenv("BEETS_UI_DEMO", "1")
    async with app.router.lifespan_context(app):
        data = (await client.get("/api/state")).json()
        assert data["demo"] and data["jobs"] and data["albums"]
    assert not list(tmp_path.iterdir())


def test_comparison_evidence_and_older_reports():
    old = {
        "distance": 0.2,
        "penalties": ["year"],
        "mapping": [{"file": "1.flac", "title": "A", "target": "B", "index": 1}],
    }
    new = {
        "distance": 0.2,
        "penalties": [{"name": "year", "weight": 0.2}],
        "missing": [{"index": 2, "target": "C", "target_length": 61.5}],
        "extra": [],
        "url": "https://example.org/release",
    }
    job = {
        "id": "a",
        "source": "A",
        "history": [{"status": "needs_review"}],
        "candidates": [old, new],
    }
    before, after = Job.model_validate(job).candidates
    assert Job.model_validate(job).stored is None
    assert before.penalties[0].name == "year" and before.penalties[0].weight is None
    assert before.mapping[0].target == "B" and before.missing is None
    assert after.penalties[0].weight == 0.2 and after.extra == []
    assert after.missing[0].target_length == 61.5
    with pytest.raises(ValueError):
        Job.model_validate({**job, "candidates": [{**new, "url": "javascript:x"}]})


@pytest.mark.anyio
async def test_accept_forwards_only_typed_same_site_requests(
    monkeypatch, tmp_path, client
):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    monkeypatch.setenv("BEETS_UI_WORKER_TOKEN", "secret")
    seen = []
    answers = [(202, {"attempt": "new"}), (409, {"error": "superseded"}), (401, {})]

    async def worker(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
        if head.startswith("get /pause "):  # Asked for all the time
            writer.write(b'HTTP/1.0 200 X\r\n\r\n{"held": false}')
            await writer.drain()
            writer.close()
            return
        size = int(head.split("content-length: ")[1].split("\r\n")[0])
        seen.append((head, json.loads(await reader.readexactly(size))))
        status, body = answers.pop(0)
        body = json.dumps(body).encode()
        writer.write(f"HTTP/1.0 {status} X\r\n\r\n".encode() + body)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(worker, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setenv("BEETS_UI_WORKER", f"http://127.0.0.1:{port}")
    url, release = "/api/jobs/abc/accept", "00000000-0000-0000-0000-000000000001"
    named = {"release": release, "provider": "MusicBrainz"}
    ours = {"X-Beets-UI": "1"}

    async def post(json, headers=ours):
        response = await client.post(url, json=json, headers=headers)
        return response.status_code, response.json()

    async with app.router.lifespan_context(app):
        assert (await client.get("/api/state")).json()["actions"]
        assert (await post(named, {}))[0] == 403
        assert (await post({"release": "", "provider": "Discogs"}))[0] == 422
        assert (await post({"release": "1"}))[0] == 422
        assert not seen
        assert await post(named) == (202, {"attempt": "new"})
        [(head, body)] = seen
        assert body == {"job": "abc", **named}
        assert "authorization: bearer secret" in head
        assert await post(named) == (409, {"detail": "superseded"})
        assert await post(named) == (502, {"detail": "worker_error"})
        retry = url.replace("accept", "retry")
        assert (await client.post(retry)).status_code == 403
        answers.append((202, {"attempt": "again"}))
        response = await client.post(retry, headers=ours)
        assert response.json() == {"attempt": "again"}
        assert seen[-1][0].startswith("post /retry ") and seen[-1][1] == {"job": "abc"}
        answers.append((202, {"attempt": "loaded"}))
        response = await client.post(retry, headers=ours, json={"release": "12345"})
        assert response.status_code == 422
        response = await client.post(retry, headers=ours, json={"release": release})
        assert response.json() == {"attempt": "loaded"}
        assert seen[-1][1] == {"job": "abc", "release": release}
        link = {"release": "https://www.discogs.com/release/1-A"}
        answers.append((202, {"attempt": "linked"}))
        response = await client.post(retry, headers=ours, json=link)
        assert response.json() == {"attempt": "linked"}
        assert seen[-1][1] == {"job": "abc", **link}
        as_is = url.replace("accept", "as-is")
        assert (await client.post(as_is)).status_code == 403
        answers.append((202, {"attempt": "kept"}))
        response = await client.post(as_is, headers=ours)
        assert response.json() == {"attempt": "kept"}
        assert seen[-1][0].startswith("post /as-is ") and seen[-1][1] == {"job": "abc"}
        old = {"album": 7, "revision": "a" * 64}
        for existing in ("keep", old):
            answers.append((202, {"attempt": "both"}))
            body = {**named, "existing": existing}
            assert await post(body) == (202, {"attempt": "both"})
            assert seen[-1][1] == {"job": "abc", **body}
        for bad in ("replace", {"album": 7}, {**old, "revision": "x"}):
            assert (await post({**named, "existing": bad}))[0] == 422
        server.close()
        await server.wait_closed()
        assert await post(named) == (
            503,
            {"detail": "worker_unavailable"},
        )


def test_a_duplicate_needs_a_choice_before_it_can_be_imported():
    history = [{"status": "duplicate", "reason": "duplicate"}]
    job = Job(id="a", source="a", content="c", duplicates=[7], history=history)
    [row] = state([job], None)["jobs"]
    assert row["comparable"] and not row["acceptable"]
    decision = Decision(choice="ignored", job="a")
    [row] = triage([row], {"a": decision}, datetime.now(UTC))
    assert not row["comparable"]
    # Reports from before the content was recorded need a new match.
    [row] = state([job.model_copy(update={"content": None})], None)["jobs"]
    assert not row["comparable"] and row["retryable"]


def test_an_import_can_be_matched_again_once_deleted():
    def at(day):
        return f"2026-01-0{day}T00:00:00Z"

    done = {"status": "imported", "at": at(2)}
    job = Job(id="a", source="a", album_id=7, history=[done])
    facts = {"id": "delete-1", "size": 1, "folders": []}
    for album, day, status, expected in (
        (7, 3, "deleted", True),
        (7, 3, "failed", False),
        (7, 1, "deleted", False),  # An earlier album with this ID
        (8, 3, "deleted", False),
    ):
        history = [{"status": status, "at": at(day)}]
        removal = Removal(**facts, album_id=album, history=history)
        [row] = state([job], None, removals=[removal])["jobs"]
        assert row["retryable"] is expected


def test_only_current_sources_can_be_retried():
    def job(key, status="needs_review", reason="weak", **extra):
        return Job(
            id=key, source=key, history=[{"status": status, "reason": reason}], **extra
        )

    cases = {
        "whole": job("whole", fingerprint="f", whole=True),
        "siblings": job("siblings", fingerprint="f", whole=False),
        "never_matched": job("never_matched", "failed", "command_failed"),
        "gone": job("gone", reason="source_missing"),
        "away": Job(
            id="away",
            source="away",
            history=[
                {
                    "status": "needs_review",
                    "reason": "source_missing",
                    "at": "2026-01-02T00:00:00Z",
                }
            ],
        ),
        "scheduled": job(
            "scheduled",
            "failed",
            "provider_failure",
            fingerprint="f",
            whole=True,
            retries=1,
            retry_at="2026-01-02T00:00:00Z",
        ),
        "done": job("done", "imported", None, whole=True, album_id=1),
    }
    rows = state(cases.values(), None)["jobs"]
    assert {r["id"] for r in rows if r["retryable"]} == {
        "whole",
        "siblings",
        "never_matched",
        "scheduled",
        "away",
    }


def test_decisions_follow_unchanged_files():
    now = datetime(2026, 1, 2, tzinfo=UTC)

    def aside(decision, key="new", status="needs_review", reason="weak", files="f"):
        extra = {"album_id": 1} if status == "imported" else {}
        step = {"status": status, "reason": reason}
        job = Job(id=key, source="A", fingerprint=files, history=[step], **extra)
        [row] = triage(state([job], None)["jobs"], {"A": decision}, now)
        assert not (row.get("set_aside") and row["retryable"])
        return "set_aside" in row

    ignored = Decision(choice="ignored", job="old", fingerprint="f")
    assert aside(ignored, "old") and aside(ignored)
    assert aside(ignored, status="failed", reason="provider_failure")
    assert aside(ignored, "old", reason="source_missing", files=None)
    assert not aside(ignored, files=None)
    assert not aside(ignored, "old", files="changed")
    assert not aside(ignored, files="changed")
    assert not aside(ignored, status="failed", reason="partial_import")
    assert aside(ignored, "old", status="failed", reason="partial_import")
    assert not aside(ignored, status="matching")
    assert not aside(ignored, status="imported")
    unknown = Decision(choice="ignored", job="old")
    assert aside(unknown, "old", files=None)
    assert not aside(unknown, files=None) and not aside(unknown, "old")
    for days, expected in ((1, True), (0, False)):
        later = now + timedelta(days=days)
        deferred = ignored.model_copy(update={"choice": "deferred", "until": later})
        assert aside(deferred) is expected


@pytest.mark.anyio
async def test_decisions_need_no_worker_and_survive_a_restart(
    monkeypatch, tmp_path, client
):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.delenv("BEETS_UI_WORKER", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    for key, day in (("old", 1), ("new", 2)):
        step = {"status": "needs_review", "at": f"2026-01-0{day}T00:00:00Z"}
        job = {"id": key, "source": "A", "fingerprint": "f", "history": [step]}
        (tmp_path / f"{key}.json").write_text(json.dumps(job))

    async def post(key, choice, site="1"):
        headers = {"X-Beets-UI": site}
        url = f"/api/jobs/{key}/decision"
        response = await client.post(url, json={"choice": choice}, headers=headers)
        return response.status_code

    async def aside():
        rows = (await client.get("/api/state")).json()["jobs"]
        return {row["id"]: row["set_aside"] for row in rows if "set_aside" in row}

    async with app.router.lifespan_context(app):
        assert await post("new", "ignored", "") == 403
        assert await post("new", "deleted") == 422
        assert await post("gone", "ignored") == 404
        assert await post("old", "ignored") == 409
        assert await aside() == {}
        assert await post("new", "ignored") == 200
    async with app.router.lifespan_context(app):
        assert await aside() == {"new": {"choice": "ignored", "until": None}}
        assert await post("new", "deferred") == 200
        assert (await aside())["new"]["until"]
        assert await post("new", None) == 200
        assert await aside() == {}
    async with app.router.lifespan_context(app):
        assert await aside() == {}


@pytest.mark.anyio
async def test_the_worker_catches_up_with_held_retries(monkeypatch, tmp_path, client):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    monkeypatch.setenv("BEETS_UI_WORKER", "http://worker")
    at = "2026-01-01T00:00:00Z"
    step = {"status": "failed", "reason": "provider_failure", "at": at}
    job = {"id": "a", "source": "A", "fingerprint": "f", "history": [step]}
    report = tmp_path / "a.json"
    report.write_text(json.dumps(job | {"retry_at": at}))
    seen = []

    async def call(_, operation, body):
        seen.append((operation, body["hold"]))
        if len(seen) == 1:
            raise HTTPException(503, "worker_unavailable")
        body = to_jsonable_python(body["hold"])
        report.write_text(json.dumps(job | {"retry_at": at, "hold": body}))

    monkeypatch.setattr("backend.worker.Worker.call", call)
    url, headers = "/api/jobs/a/decision", {"X-Beets-UI": "1"}

    async def agree(choice):
        await client.post(url, json={"choice": choice}, headers=headers)
        for _ in range(80):
            await asyncio.sleep(0.1)
            rows = triage(
                app.state.data["jobs"], app.state.decisions, datetime.now(UTC)
            )
            if seen and not list(holds(rows)):
                return seen[-1]
        raise AssertionError("The worker never agreed")

    async with app.router.lifespan_context(app):
        assert await agree("ignored") == ("hold", {"until": None})
        assert len(seen) >= 2
        assert (await agree("deferred"))[1]["until"] > datetime.now(UTC)
        assert await agree(None) == ("hold", None)


@pytest.mark.anyio
async def test_deleting_needs_the_shown_revision(monkeypatch, tmp_path, client):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    monkeypatch.setenv("BEETS_UI_WORKER", "http://worker")
    steps = [
        {"status": status, "at": f"2026-01-0{day}T00:00:00Z"}
        for day, status in enumerate(("queued", "deleting", "deleted"), 1)
    ]
    report = {"id": "delete-a", "album_id": 7, "size": 9, "folders": ["/music/A"]}
    report |= {"left": ["/music/A/rip.log"], "history": steps}
    (tmp_path / "delete-a.json").write_text(json.dumps(report))
    seen = []

    async def call(_, operation, body):
        seen.append((operation, body))
        return "delete-b"

    monkeypatch.setattr("backend.worker.Worker.call", call)
    good = {"revision": "a" * 64}

    async def post(album="7", body=good, site="1"):
        url, headers = f"/api/library/{album}/delete", {"X-Beets-UI": site}
        return (await client.post(url, json=body, headers=headers)).status_code

    async with app.router.lifespan_context(app):
        assert await post(site="") == 403
        for bad in ({}, {"revision": "x"}):
            assert await post(body=bad) == 422
        assert await post("x") == 422 and not seen
        assert await post() == 202
        assert seen == [("delete", {"album": 7, **good})]
        data = (await client.get("/api/state")).json()
        [removal] = data["removals"]
        assert (removal["status"], removal["left"]) == ("deleted", report["left"])
        assert data["jobs"] == [] and data["health"]["errors"] == 0


@pytest.mark.anyio
async def test_the_library_is_read_through_the_worker(monkeypatch, tmp_path, client):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.delenv("BEETS_UI_WORKER", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    answers = {
        "albums": httpx2.Response(200, json={"albums": []}),
        "albums/1": httpx2.Response(404, json={}),
        "albums/1/art": httpx2.Response(
            200, content=b"x", headers={"content-type": "image/png"}
        ),
        "albums/2/art": httpx2.Response(
            200, content=b"x", headers={"content-type": "text/html"}
        ),
        "albums/2": httpx2.Response(503, json={}),
        "files/abc": httpx2.Response(200, json={"items": [], "size": 0}),
        "repairs/1": httpx2.Response(200, json={"cover": None, "find": None}),
        "refresh/1": httpx2.Response(200, json={"refresh": None}),
        "scan": httpx2.Response(200, json={"running": True}),
    }
    seen = []

    async def reach(_, method, path, params):
        seen.append((method, params))
        return answers[path]

    monkeypatch.setattr("backend.worker.Worker.reach", reach)

    async def get(path):
        response = await client.get("/api/library" + path)
        return response.status_code

    async with app.router.lifespan_context(app):
        assert await get("") == 404 and not seen
        app.state.worker = Worker("http://worker")
        assert await get("?q=a%26b&sort=year&offset=60") == 200
        expected = {"q": "a&b", "format": "", "sort": "year", "offset": 60, "limit": 60}
        assert seen == [("GET", expected)]
        for bad in ("?sort=x", "?limit=999", "/x", "/0"):
            assert await get(bad) == 422
        assert [await get(p) for p in ("/1", "/2", "/1/art", "/2/art")] == [
            404,
            503,
            200,
            502,
        ]
        response = await client.get("/api/jobs/abc/files")
        assert response.json() == {"items": [], "size": 0}
        assert (await client.get("/api/scan")).json() == {"running": True}
        assert (await client.post("/api/scan")).status_code == 403
        assert await get("/1/repairs") == 200
        assert await get("/1/refresh") == 200
        asked = []

        async def call(_, operation, body):
            asked.append((operation, body))

        monkeypatch.setattr("backend.worker.Worker.call", call)
        headers = {"X-Beets-UI": "1"}
        for body in (None, {"switch": True}):
            response = await client.post(
                "/api/library/1/refresh", json=body, headers=headers
            )
            assert response.status_code == 202
        assert asked == [
            ("refresh", {"album": 1}),
            ("refresh", {"album": 1, "switch": True}),
        ]
        for path in ("repairs/cover", "refresh", "refresh/apply"):
            response = await client.post(f"/api/library/1/{path}", json={})
            assert response.status_code == 403


def test_an_attempt_covers_every_disc_it_joined():
    def job(key, source, day, folders):
        at = f"2026-01-0{day}T00:00:00Z"
        step = {"status": "needs_review", "reason": "weak", "at": at}
        return Job(id=key, source=source, covers=folders, history=[step])

    jobs = [
        job("first", "CD1", 1, ["CD1"]),
        job("second", "CD2", 2, ["CD2"]),
        job("joined", "CD1", 3, ["CD1", "CD2"]),
    ]
    assert [r["id"] for r in state(jobs, None)["jobs"] if r["current"]] == ["joined"]


@pytest.mark.anyio
async def test_pausing_follows_the_worker(monkeypatch, tmp_path, client):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    monkeypatch.setenv("BEETS_UI_WORKER", "http://worker")

    async def call(_, operation, body):
        assert operation == "pause"
        if body["paused"]:
            (tmp_path / "paused").touch()
        else:
            (tmp_path / "paused").unlink()

    answers = [
        {"held": False},
        {"held": True, "version": "0.12.0", "watch": {"error": None}},
    ]

    async def reach(_, method, path, **options):
        assert (method, path) == ("GET", "pause")
        if not answers:
            raise HTTPException(503, "worker_unavailable")
        return httpx2.Response(200, json=answers.pop(0))

    monkeypatch.setattr("backend.worker.Worker.call", call)
    monkeypatch.setattr("backend.worker.Worker.reach", reach)
    async with app.router.lifespan_context(app):
        seen, plugins = [], []
        while "down" not in seen:
            state = (await client.get("/api/state")).json()
            if state["importer"] and state["importer"] not in seen:
                seen.append(state["importer"])
                plugins.append((state["plugins"], state["watch"]))
            await asyncio.sleep(0.1)
        assert seen == ["free", "held", "down"]
        assert plugins == [
            ("0.11.0 or older", None),
            ("0.12.0", {"error": None}),
            (None, None),
        ]
        assert (
            await client.post("/api/pause", json={"paused": True})
        ).status_code == 403
        for paused in (True, False):
            headers = {"X-Beets-UI": "1"}
            answer = await client.post(
                "/api/pause", json={"paused": paused}, headers=headers
            )
            assert answer.status_code == 202
            for _ in range(40):
                if (await client.get("/api/state")).json()["paused"] == paused:
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError("The state did not follow")


def test_what_to_tell(tmp_path):
    start = datetime(2026, 1, 1, tzinfo=UTC)

    def job(key, status="needs_review", reason="weak", **extra):
        step = {"status": status, "reason": reason, "at": start}
        extra |= {"album_id": 1} if status == "imported" else {}
        return Job(id=key, source=f"/d/{key}", history=[step], **extra)

    def looked(push, jobs, minutes=0, decisions=()):
        now = start + timedelta(minutes=minutes)
        rows = triage(state(jobs, None)["jobs"], dict(decisions), now)
        return {row["id"]: topic(row, now) for row in push.news(rows, now)}

    (tmp_path / "feed").mkdir()
    store = Store(tmp_path / "db", tmp_path / "feed")
    push = Push(store.db, store.lock)
    jobs = [job("old")]
    assert looked(push, jobs) == {}  # There before anyone asked
    jobs += [
        job("weak"),
        job("twice", "duplicate", "duplicate"),
        job("lost", reason="missed"),
        job("alike", reason="possible_match"),
        job("mine", "imported", decision="manual"),
        job("auto", "imported", decision="automatic"),
        job("running", "matching"),
        job("down", "failed", "provider_failure"),
        job("again", "failed", "provider_failure", retry_at=start),
        job("aside", fingerprint="f"),
    ]
    aside = {"/d/aside": Decision(choice="ignored", job="aside", fingerprint="f")}
    assert looked(push, jobs, decisions=aside) == {
        "weak": "review",
        "twice": "review",
        "lost": "missed",
        "alike": "missed",
        "auto": "imported",
    }
    # The worker plans another lookup at once, or not at all.
    assert looked(push, jobs, 3, aside) == {"down": "review"}
    push = Push(store.db, store.lock)
    assert looked(push, jobs, 3, aside) == {}
    store.db.close()


@pytest.mark.anyio
async def test_notifications_reach_the_browsers_that_asked(
    monkeypatch, tmp_path, client
):
    monkeypatch.delenv("BEETS_UI_DEMO", raising=False)
    monkeypatch.delenv("BEETS_UI_WORKER", raising=False)
    monkeypatch.setenv("BEETS_UI_FEED", str(tmp_path))
    private = ec.generate_private_key(ec.SECP256R1())
    point = private.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    keys = {"p256dh": b64urlencode(point), "auth": b64urlencode(b"a" * 16)}
    sent = []

    def service(_, url, data, headers, **options):
        plain = http_ece.decrypt(data, private_key=private, auth_secret=b"a" * 16)
        sent.append((url.rsplit("/", 1)[1], json.loads(plain)))
        assert headers["authorization"].startswith("vapid t=") and headers["ttl"] != "0"
        answer = requests.Response()
        name = url.rsplit("/", 1)[1]
        answer.status_code = {"gone": 410, "bad": 403}.get(name, 201)
        return answer

    monkeypatch.setattr("requests.Session.post", service)
    monkeypatch.setattr("requests.post", partial(service, None))

    async def choose(name, *topics, **headers):
        where = {"endpoint": f"https://push.test/{name}", "keys": keys}
        body = {"subscription": where, "topics": topics}
        return (await client.post("/api/push", json=body, headers=headers)).status_code

    def report(key, status, **extra):
        step = {"status": status, "at": datetime.now(UTC).isoformat()}
        job = {"id": key, "source": key, "history": [step], "title": key, **extra}
        (tmp_path / f"{key}.json").write_text(json.dumps(job))

    async def arrived(count):
        for _ in range(80):
            if len(sent) >= count:
                break
            await asyncio.sleep(0.1)
        return sorted(sent, key=str)

    async with app.router.lifespan_context(app):
        assert len((await client.get("/api/push")).json()["key"]) == 87
        assert await choose("all", "review") == 403
        site = {"X-Beets-UI": "1"}
        assert await choose("all", "review", "imported", **site) == 200
        assert await choose("gone", "review", **site) == 200
        assert await choose("off", "review", **site) == 200
        assert await choose("off", **site) == 200
        report("a", "needs_review", artist="Artist")
        review = {
            "title": "Import needs a review",
            "body": "Artist — a",
            "url": "#inbox/a",
        }
        assert await arrived(2) == [("all", review), ("gone", review)]
        sent.clear()
        for name, status in (("all", 200), ("gone", 404), ("bad", 502)):
            if name == "bad":
                assert await choose(name, "missed", **site) == 200
            body = {"endpoint": f"https://push.test/{name}"}
            answer = await client.post("/api/push/test", json=body, headers=site)
            assert answer.status_code == status
        assert [(name, text.get("always")) for name, text in sent] == [
            ("all", True),
            ("bad", True),
        ]
        assert await choose("bad", **site) == 200
        sent.clear()
        for key in "bcde":
            report(key, "failed", reason="partial_import")
        extra = {"decision": "automatic", "unanswered": "MusicBrainz"}
        report("f", "imported", album_id=1, **extra)
        found = await arrived(2)
        assert [name for name, _ in found] == ["all", "all"]
        assert {
            "title": "Imported",
            "body": "f\nMusicBrainz did not answer",
            "url": "#activity/f",
        } in [text for _, text in found]
        assert "4 imports need you" in [text["title"] for _, text in found]
        assert len(app.state.push.browsers()) == 1
