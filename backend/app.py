import asyncio
import logging
import os
import re
import sqlite3
import tomllib
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, PositiveInt

from . import demo
from .push import Browser, Push
from .state import (
    ATTENTION,
    Decision,
    Existing,
    Store,
    holds,
    remember,
    triage,
)
from .worker import Worker

log = logging.getLogger("uvicorn.error")
DEFER = timedelta(days=7)
# The plugins are released with this service, under one version.
PACKAGE = Path(__file__).parent.parent / "worker/pyproject.toml"
VERSION = tomllib.loads(PACKAGE.read_text())["project"]["version"]


async def notify():
    """Tell the browsers that asked for it what became of new downloads."""
    while True:
        now = datetime.now(UTC)
        rows = triage(app.state.data["jobs"], app.state.decisions, now)
        try:
            news = await asyncio.to_thread(app.state.push.news, rows, now)
            if news:
                await app.state.push.tell(news, now)
        except sqlite3.Error as error:
            log.warning("Could not look for news (%s)", type(error).__name__)
        await asyncio.sleep(2)


@asynccontextmanager
async def notifying(db, lock):
    app.state.push = Push(db, lock)
    task = asyncio.create_task(notify())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def lifespan(app):
    if os.getenv("BEETS_UI_DEMO") == "1":
        app.state.revision = 0

        def changed(data):
            app.state.data = data
            app.state.revision += 1

        app.state.worker = demo.Demo(changed)
        app.state.decisions = app.state.worker.decisions
        app.state.decide = partial(remember, app.state.decisions)
        app.state.importer, app.state.plugins = "held", VERSION
        app.state.watch = {"error": None}
        app.state.art = None
        async with notifying(
            sqlite3.connect(":memory:", check_same_thread=False), Lock()
        ):
            yield
        return

    feed = Path(os.getenv("BEETS_UI_FEED", ".bench/feed"))
    store = Store(Path(os.getenv("BEETS_UI_DB", ".bench/ui.sqlite")), feed)
    app.state.decisions = store.decisions
    app.state.decide = store.decide
    app.state.art = feed / "art"
    url = os.getenv("BEETS_UI_WORKER")
    app.state.worker = Worker(url) if url else None

    shutdown = asyncio.Event()

    async def rest():
        with suppress(TimeoutError):
            await asyncio.wait_for(shutdown.wait(), timeout=2)
        return not shutdown.is_set()

    async def refresh():
        while await rest():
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
                    await app.state.worker.call("hold", {"job": job, "hold": hold})
                except HTTPException as error:
                    if error.status_code != 409:
                        break
            await rest()

    async def ping():
        # The feed only says that a pause was asked for, not that it holds.
        while not shutdown.is_set():
            try:
                held, plugins, watch = await app.state.worker.status()
                importer = "held" if held else "free"
            except HTTPException, ValueError, KeyError:
                importer, plugins, watch = "down", None, None
            now = importer, plugins, watch
            if now != (app.state.importer, app.state.plugins, app.state.watch):
                app.state.importer, app.state.plugins, app.state.watch = now
                app.state.revision += 1
            await rest()

    store.poll()
    app.state.data = store.data
    app.state.revision = 1
    # Not known yet, or no worker
    app.state.importer = app.state.plugins = app.state.watch = None
    tasks = [asyncio.create_task(refresh())]
    if app.state.worker:
        tasks += [asyncio.create_task(hold()), asyncio.create_task(ping())]
    try:
        async with notifying(store.db, store.lock):
            yield
    finally:
        shutdown.set()
        await asyncio.gather(*tasks)
        with store.lock:  # A thread that was left behind may still read.
            store.db.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/state")
async def read_state():
    data = app.state.data
    return {
        **data,
        "jobs": triage(data["jobs"], app.state.decisions, datetime.now(UTC)),
        "actions": bool(app.state.worker),
        "importer": app.state.importer,
        "version": VERSION,
        "plugins": app.state.plugins,
        "watch": app.state.watch,
    }


class AsIs(BaseModel):
    # Only for a duplicate: keep the album already there, or replace it.
    existing: Literal["keep"] | Existing | None = None


class Accept(AsIs):
    release: Annotated[str, Field(min_length=1, max_length=500)]
    provider: Annotated[str, Field(min_length=1, max_length=80)]


class Retry(BaseModel):
    # A link goes to Beets, which knows those of each provider it has enabled.
    release: UUID | Annotated[str, Field(pattern=r"^https?://\S{1,500}$")] | None = None


class Decide(BaseModel):
    choice: Literal["ignored", "deferred"] | None


class Pause(BaseModel):
    paused: bool


class Delete(BaseModel):
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Compare(BaseModel):
    switch: bool = False


class Preview(BaseModel):
    preview: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


JobId = Annotated[str, PathParam(pattern=r"^[\w-]{1,80}$")]


def same_site(x_beets_ui: Annotated[str | None, Header()] = None):
    # Another site cannot set this header without a preflight, which fails here.
    if not x_beets_ui:
        raise HTTPException(403, "missing_header")


async def ask(operation, **body):
    """Forward one typed request, with only what it says."""
    if not app.state.worker:
        raise HTTPException(404, "actions_disabled")
    body = {name: value for name, value in body.items() if value is not None}
    return {"attempt": await app.state.worker.call(operation, body)}


def reading():
    if not app.state.worker:
        raise HTTPException(404, "library_disabled")
    return app.state.worker


@app.post("/api/jobs/{job}/accept", status_code=202, dependencies=[Depends(same_site)])
async def accept(job: JobId, body: Accept):
    named = {"release": body.release, "provider": body.provider}
    return await ask("accept", job=job, **named, existing=body.existing)


@app.post("/api/jobs/{job}/as-is", status_code=202, dependencies=[Depends(same_site)])
async def as_is(job: JobId, body: AsIs | None = None):
    return await ask("as-is", job=job, existing=body and body.existing)


@app.post("/api/jobs/{job}/retry", status_code=202, dependencies=[Depends(same_site)])
async def retry(job: JobId, body: Retry | None = None):
    """Search again, or load one release for review."""
    return await ask("retry", job=job, release=body and body.release)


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
    return await ask("pause", paused=body.paused)


@app.get("/api/push")
async def push_key():
    """What a browser needs to accept notifications from this service only."""
    return {"key": app.state.push.key}


@app.post("/api/push", dependencies=[Depends(same_site)])
async def subscribe(body: Browser):
    """Choose what one browser hears about. No topic turns it off."""
    await asyncio.to_thread(app.state.push.subscribe, body)
    return {}


class Endpoint(BaseModel):
    endpoint: str


@app.post("/api/push/test", dependencies=[Depends(same_site)])
async def test_push(body: Endpoint):
    """Send a notification to one browser that asked for some."""
    sent = await app.state.push.test(body.endpoint)
    if sent is None:
        raise HTTPException(404, "unknown_browser")
    if not sent:
        raise HTTPException(502, "push_failed")
    return {}


@app.get("/api/jobs/{job}/files")
async def files(job: JobId):
    """The quality of a download, to compare with an album in the library."""
    return await reading().read(f"files/{job}")


@app.get("/api/library")
async def browse(
    q: Annotated[str, Query(max_length=200)] = "",
    format: Annotated[str, Query(max_length=40)] = "",
    sort: Literal["added", "artist", "year"] = "added",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
):
    params = {"q": q, "format": format, "sort": sort, "offset": offset, "limit": limit}
    return await reading().read("albums", **params)


@app.get("/api/scan")
async def read_scan():
    """The last scan of the library, and whether one is running."""
    return await reading().read("scan")


@app.post("/api/scan", status_code=202, dependencies=[Depends(same_site)])
async def scan():
    return await ask("scan")


@app.get("/api/library/{album}")
async def album(album: PositiveInt):
    return await reading().read(f"albums/{album}")


@app.post(
    "/api/library/{album}/delete", status_code=202, dependencies=[Depends(same_site)]
)
async def delete(album: PositiveInt, body: Delete):
    """Delete the album as it was shown. The worker refuses if it has changed."""
    return await ask("delete", album=album, revision=body.revision)


@app.get("/api/library/{album}/repairs")
async def read_repairs(album: PositiveInt):
    """What became of the repairs asked for since the worker started."""
    return await reading().read(f"repairs/{album}")


@app.post(
    "/api/library/{album}/repairs/{kind}",
    status_code=202,
    dependencies=[Depends(same_site)],
)
async def repair(album: PositiveInt, kind: Literal["cover", "find"]):
    """Fetch a cover, or look for the download that has what is missing."""
    return await ask(kind, album=album)


@app.get("/api/library/{album}/refresh")
async def read_refresh(album: PositiveInt):
    """What refreshing the metadata of an album would change, or has changed."""
    return await reading().read(f"refresh/{album}")


@app.post(
    "/api/library/{album}/refresh", status_code=202, dependencies=[Depends(same_site)]
)
async def compare(album: PositiveInt, body: Compare | None = None):
    """Look up the release of an album and compare. Or, for one from Discogs, the
    same release on MusicBrainz. This changes nothing."""
    return await ask("refresh", album=album, switch=body and body.switch)


@app.post(
    "/api/library/{album}/refresh/apply",
    status_code=202,
    dependencies=[Depends(same_site)],
)
async def retag(album: PositiveInt, body: Preview):
    """Write the changes of one preview to the library and the files."""
    return await ask("retag", album=album, preview=body.preview)


@app.get("/api/library/{album}/art")
async def album_art(album: PositiveInt):
    response = await reading().fetch(f"albums/{album}/art")
    kind = response.headers["content-type"]
    if kind not in ("image/jpeg", "image/png"):
        raise HTTPException(502, "worker_error")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=300",
    }
    return Response(response.content, media_type=kind, headers=headers)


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
