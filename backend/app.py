import asyncio
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, PositiveInt
from pydantic_core import to_jsonable_python

from . import demo
from .state import (
    ATTENTION,
    Decision,
    Existing,
    Store,
    holds,
    remember,
    state,
    triage,
)

DEFER = timedelta(days=7)


@asynccontextmanager
async def lifespan(app):
    if os.getenv("BEETS_UI_DEMO") == "1":
        *app.state.demo, app.state.decisions = demo.demo()
        app.state.removals = []
        app.state.repairs = {}
        app.state.refreshes = {}
        app.state.scan = {"running": False, "error": None, "result": None}
        app.state.data = state(*app.state.demo, demo=True)
        app.state.decide = partial(remember, app.state.decisions)
        app.state.revision = 1
        app.state.importer = "held"
        app.state.art = None
        app.state.worker = None
        yield
        return

    feed = Path(os.getenv("BEETS_UI_FEED", ".bench/feed"))
    store = Store(Path(os.getenv("BEETS_UI_DB", ".bench/ui.sqlite")), feed)
    app.state.decisions = store.decisions
    app.state.decide = store.decide
    app.state.art = feed / "art"
    app.state.worker = os.getenv("BEETS_UI_WORKER")

    shutdown = asyncio.Event()

    async def refresh():
        while True:
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=2)
                return
            except TimeoutError:
                pass
            try:
                await asyncio.to_thread(store.poll)
            except sqlite3.Error:
                app.state.data = {
                    **store.data,
                    "health": {**store.data["health"], "errors": store.errors + 1},
                }
            else:
                if app.state.data is store.data:
                    continue
                app.state.data = store.data
            app.state.revision += 1

    async def hold():
        # Repeated until the reports agree, so a worker that was down catches up.
        while not shutdown.is_set():
            rows = triage(
                app.state.data["jobs"], app.state.decisions, datetime.now(UTC)
            )
            for job, hold in holds(rows):
                try:
                    await call_worker("hold", {"job": job, "hold": hold})
                except HTTPException as error:
                    if error.status_code != 409:
                        break
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=2)
            except TimeoutError:
                pass

    async def ping():
        # The feed only says that a pause was asked for, not that it holds.
        while not shutdown.is_set():
            try:
                held = (await reach_worker("GET", "pause")).json()["held"]
                importer = "held" if held else "free"
            except (HTTPException, ValueError, KeyError):
                importer = "down"
            if importer != app.state.importer:
                app.state.importer = importer
                app.state.revision += 1
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=2)
            except TimeoutError:
                pass

    store.poll()
    app.state.data = store.data
    app.state.revision = 1
    app.state.importer = None  # Not known yet, or no worker
    tasks = [asyncio.create_task(refresh())]
    if app.state.worker:
        tasks += [asyncio.create_task(hold()), asyncio.create_task(ping())]
    try:
        yield
    finally:
        shutdown.set()
        await asyncio.gather(*tasks)
        store.db.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/state")
async def read_state():
    data = app.state.data
    return {
        **data,
        "jobs": triage(data["jobs"], app.state.decisions, datetime.now(UTC)),
        "actions": data["demo"] or bool(app.state.worker),
        "importer": app.state.importer,
    }


class AsIs(BaseModel):
    # Only for a duplicate: keep the album already there, or replace it.
    existing: Literal["keep"] | Existing | None = None


class Accept(AsIs):
    release: UUID


class Retry(BaseModel):
    release: UUID | None = None


class Decide(BaseModel):
    choice: Literal["ignored", "deferred"] | None


class Pause(BaseModel):
    paused: bool


class Delete(BaseModel):
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Preview(BaseModel):
    preview: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


JobId = Annotated[str, PathParam(pattern=r"^[\w-]{1,80}$")]


def same_site(x_beets_ui: Annotated[str | None, Header()] = None):
    # Another site cannot set this header without a preflight, which fails here.
    if not x_beets_ui:
        raise HTTPException(403, "missing_header")


@app.post("/api/jobs/{job}/accept", status_code=202, dependencies=[Depends(same_site)])
async def accept(job: JobId, body: Accept):
    return await request("accept", job, str(body.release), body.existing)


@app.post("/api/jobs/{job}/as-is", status_code=202, dependencies=[Depends(same_site)])
async def as_is(job: JobId, body: AsIs | None = None):
    return await request("as-is", job, existing=body and body.existing)


@app.post("/api/jobs/{job}/retry", status_code=202, dependencies=[Depends(same_site)])
async def retry(job: JobId, body: Retry | None = None):
    """Search again, or load one release for review."""
    release = str(body.release) if body and body.release else None
    return await request("retry", job, release)


@app.post("/api/jobs/{job}/decision", dependencies=[Depends(same_site)])
async def decide(job: JobId, body: Decide):
    """Set a source aside, or restore it. It works while the worker is down."""
    row = next((row for row in app.state.data["jobs"] if row["id"] == job), None)
    if not row:
        raise HTTPException(404, "unknown_job")
    if not row["current"] or row["status"] not in ATTENTION:
        raise HTTPException(409, "superseded")
    decision = body.choice and Decision(
        choice=body.choice,
        until=datetime.now(UTC) + DEFER if body.choice == "deferred" else None,
        job=job,
        fingerprint=row["fingerprint"],
    )
    await asyncio.to_thread(app.state.decide, row["source"], decision)
    app.state.revision += 1
    return {}


@app.post("/api/pause", status_code=202, dependencies=[Depends(same_site)])
async def pause(body: Pause):
    """Make new imports wait, or let them continue. The state follows shortly."""
    if app.state.data["demo"]:
        demo_refresh(body.paused)
    elif not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    else:
        await call_worker("pause", {"paused": body.paused})
    return {}


@app.get("/api/jobs/{job}/files")
async def files(job: JobId):
    """The quality of a download, to compare with an album in the library."""
    if app.state.data["demo"]:
        return demo.files(app.state.demo[0], job)
    return (await read_library(f"files/{job}")).json()


async def request(operation, job, release=None, existing=None):
    """Forward one typed request. The worker decides whether it is still valid."""
    if app.state.data["demo"]:
        return {"attempt": demo_request(operation, job, release, existing)}
    if not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    body = {"job": job}
    body |= {"release": release} if release else {}
    body |= {"existing": existing} if existing else {}
    return {"attempt": (await call_worker(operation, body))["attempt"]}


async def reach_worker(method, path, **options):
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            return await client.request(
                method,
                f"{app.state.worker.rstrip('/')}/{path}",
                headers={
                    "Authorization": f"Bearer {os.getenv('BEETS_UI_WORKER_TOKEN', '')}"
                },
                **options,
            )
    except httpx.ConnectError as error:
        raise HTTPException(503, "worker_unavailable") from error
    except httpx.HTTPError as error:
        raise HTTPException(504, "worker_unknown") from error


async def call_worker(operation, body):
    response = await reach_worker("POST", operation, json=to_jsonable_python(body))
    try:
        answer = response.json()
    except ValueError as error:
        raise HTTPException(504, "worker_unknown") from error
    if response.status_code == 409:
        raise HTTPException(409, answer["error"])
    if response.status_code not in (200, 202):
        raise HTTPException(502, "worker_error")
    return answer


async def read_library(path, **params):
    if not app.state.worker:
        raise HTTPException(404, "library_disabled")
    response = await reach_worker("GET", path, params=params)
    if response.status_code == 404:
        raise HTTPException(404, "unknown_album")
    if response.status_code != 200:
        raise HTTPException(503, "library_unavailable")
    return response


@app.get("/api/library")
async def browse(
    q: Annotated[str, Query(max_length=200)] = "",
    format: Annotated[str, Query(max_length=40)] = "",
    sort: Literal["added", "artist", "year"] = "added",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
):
    params = {"q": q, "format": format, "sort": sort, "offset": offset, "limit": limit}
    if app.state.data["demo"]:
        return demo.browse(app.state.demo[1].albums, **params)
    return (await read_library("albums", **params)).json()


@app.get("/api/scan")
async def read_scan():
    """The last scan of the library, and whether one is running."""
    if app.state.data["demo"]:
        return app.state.scan
    return (await read_library("scan")).json()


@app.post("/api/scan", status_code=202, dependencies=[Depends(same_site)])
async def scan():
    if app.state.data["demo"]:
        app.state.scan = {**app.state.scan, "running": True}
        result = demo.scan(app.state.demo[1].albums)
        done = {"running": False, "error": None, "result": result}
        asyncio.get_running_loop().call_later(
            2, partial(setattr, app.state, "scan", done)
        )
    elif not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    else:
        await call_worker("scan", {})
    return {}


@app.get("/api/library/{album}")
async def album(album: PositiveInt):
    if app.state.data["demo"]:
        if found := demo.details(app.state.demo[1].albums, album):
            return found
        raise HTTPException(404, "unknown_album")
    return (await read_library(f"albums/{album}")).json()


@app.post(
    "/api/library/{album}/delete", status_code=202, dependencies=[Depends(same_site)]
)
async def delete(album: PositiveInt, body: Delete):
    """Delete the album as it was shown. The worker refuses if it has changed."""
    if app.state.data["demo"]:
        return {"attempt": demo_delete(album)}
    if not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    request = {"album": album, "revision": body.revision}
    return {"attempt": (await call_worker("delete", request))["attempt"]}


@app.get("/api/library/{album}/repairs")
async def read_repairs(album: PositiveInt):
    """What became of the repairs asked for since the worker started."""
    if app.state.data["demo"]:
        return app.state.repairs.get(album, {"cover": None, "find": None})
    return (await read_library(f"repairs/{album}")).json()


@app.post(
    "/api/library/{album}/repairs/{kind}",
    status_code=202,
    dependencies=[Depends(same_site)],
)
async def repair(album: PositiveInt, kind: Literal["cover", "find"]):
    """Fetch a cover, or look for the download that has what is missing."""
    if app.state.data["demo"]:
        demo_repair(album, kind)
    elif not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    else:
        await call_worker(kind, {"album": album})
    return {}


@app.get("/api/library/{album}/refresh")
async def read_refresh(album: PositiveInt):
    """What refreshing the metadata of an album would change, or has changed."""
    if app.state.data["demo"]:
        return {"refresh": app.state.refreshes.get(album)}
    return (await read_library(f"refresh/{album}")).json()


@app.post(
    "/api/library/{album}/refresh", status_code=202, dependencies=[Depends(same_site)]
)
async def refresh(album: PositiveInt):
    """Look up the release of an album and compare. This changes nothing."""
    if app.state.data["demo"]:
        demo_refreshes(album, "looking", demo.refreshed(app.state.demo[1], album))
    elif not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    else:
        await call_worker("refresh", {"album": album})
    return {}


@app.post(
    "/api/library/{album}/refresh/apply",
    status_code=202,
    dependencies=[Depends(same_site)],
)
async def retag(album: PositiveInt, body: Preview):
    """Write the changes of one preview to the library and the files."""
    if app.state.data["demo"]:
        done = {"id": body.preview, "status": "done", "at": datetime.now(UTC)}
        demo_refreshes(album, "running", done | {"left": []})
    elif not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    else:
        await call_worker("retag", {"album": album, "preview": body.preview})
    return {}


@app.get("/api/library/{album}/art")
async def album_art(album: PositiveInt):
    response = await read_library(f"albums/{album}/art")
    kind = response.headers["content-type"]
    if kind not in ("image/jpeg", "image/png"):
        raise HTTPException(502, "worker_error")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=300",
    }
    return Response(response.content, media_type=kind, headers=headers)


def demo_refresh(paused=None):
    app.state.data = state(
        *app.state.demo,
        demo=True,
        removals=app.state.removals,
        paused=app.state.data["paused"] if paused is None else paused,
    )
    app.state.revision += 1


def demo_refreshes(album, status, then):
    app.state.refreshes[album] = {"status": status, "at": datetime.now(UTC)}
    asyncio.get_running_loop().call_later(
        1, partial(app.state.refreshes.__setitem__, album, then)
    )


def demo_repair(album, kind):
    told = app.state.repairs.setdefault(album, {"cover": None, "find": None})
    told[kind] = {"status": "running", "at": datetime.now(UTC)}

    def finish():
        jobs = app.state.demo[0]
        told[kind] = demo.repaired(jobs, album, kind)
        demo_refresh()

    asyncio.get_running_loop().call_later(1, finish)


def demo_delete(album):
    _, snapshot = app.state.demo
    removal = demo.delete(snapshot.albums, album)
    if not removal:
        raise HTTPException(409, "unknown_album")
    removals = [*app.state.removals, removal]
    app.state.removals = removals

    def finish():
        demo.deleted(snapshot.albums, removal)
        demo_refresh()

    demo_refresh()
    asyncio.get_running_loop().call_later(2, finish)
    return removal.id


def demo_request(operation, job, release, existing):
    jobs, _ = app.state.demo

    def finish():
        demo.finish(attempt)
        if attempt.album_id and isinstance(existing, Existing):
            attempt.removal = demo_delete(existing.album)
        demo_refresh()

    attempt = demo.request(jobs, operation, job, release, existing)
    demo_refresh()
    asyncio.get_running_loop().call_later(2, finish)
    return attempt.id


@app.get("/api/events", response_class=EventSourceResponse)
async def events():
    seen = None
    while True:
        if seen != app.state.revision:
            seen = app.state.revision
            yield seen
        await asyncio.sleep(1)


@app.get("/api/art/{name}")
async def artwork(name: str):
    directory = app.state.art
    if not directory or not re.fullmatch(r"[a-f0-9]{64}\.(jpg|png)", name):
        raise HTTPException(404)
    path = directory / name
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})


static = Path(os.getenv("BEETS_UI_STATIC", "web/dist"))
if static.is_dir():
    app.mount("/", StaticFiles(directory=static, html=True))
