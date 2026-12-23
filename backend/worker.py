"""The importer beside Beets, over its private HTTP API."""

import os

import httpx2
from fastapi import HTTPException
from pydantic_core import to_jsonable_python


class Worker:
    def __init__(self, url):
        self.url = url.rstrip("/")

    async def reach(self, method, path, **options):
        token = os.getenv("BEETS_UI_WORKER_TOKEN", "")
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx2.AsyncClient(timeout=10, trust_env=False) as client:
                return await client.request(
                    method, f"{self.url}/{path}", headers=headers, **options
                )
        except httpx2.ConnectError as error:
            raise HTTPException(503, "worker_unavailable") from error
        except httpx2.HTTPError as error:
            raise HTTPException(504, "worker_unknown") from error

    async def status(self):
        """Whether it holds new imports back right now, its version, and how its
        own watcher does, if it has one."""
        answer = (await self.reach("GET", "pause")).json()
        # The first versions do not say theirs.
        version = answer.get("version", "0.11.0 or older")
        return answer["held"], version, answer.get("watch")

    async def call(self, operation, body):
        """Send one typed request. The worker decides whether it is still valid."""
        response = await self.reach("POST", operation, json=to_jsonable_python(body))
        try:
            answer = response.json()
        except ValueError as error:
            raise HTTPException(504, "worker_unknown") from error
        if response.status_code == 409:
            raise HTTPException(409, answer["error"])
        if response.status_code not in (200, 202):
            raise HTTPException(502, "worker_error")
        return answer.get("attempt")

    async def fetch(self, path, **params):
        response = await self.reach("GET", path, params=params)
        if response.status_code == 404:
            raise HTTPException(404, "unknown_album")
        if response.status_code != 200:
            raise HTTPException(503, "library_unavailable")
        return response

    async def read(self, path, **params):
        return (await self.fetch(path, **params)).json()
