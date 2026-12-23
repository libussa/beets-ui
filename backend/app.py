import asyncio
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse
from fastapi.staticfiles import StaticFiles

from .state import Store


@asynccontextmanager
async def lifespan(app):
    if os.getenv("BEETS_UI_DEMO") == "1":
        from .demo import demo

        app.state.data = demo()
        app.state.revision = 1
        app.state.art = None
        yield
        return

    feed = Path(os.getenv("BEETS_UI_FEED", ".bench/feed"))
    store = Store(Path(os.getenv("BEETS_UI_DB", ".bench/ui.sqlite")), feed)
    app.state.art = feed / "art"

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

    store.poll()
    app.state.data = store.data
    app.state.revision = 1
    task = asyncio.create_task(refresh())
    try:
        yield
    finally:
        shutdown.set()
        await task
        store.db.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/state")
async def read_state():
    return app.state.data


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
