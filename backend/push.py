"""Notifications in the browser about downloads, also while the page is closed."""

import asyncio
import json
import logging
from datetime import timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit

from py_vapid import Vapid02
from py_vapid.utils import b64urlencode
from pydantic import BaseModel, Field
from pywebpush import webpush

from .state import ATTENTION

log = logging.getLogger("uvicorn.error")
# Push services want a way to reach who runs the software that sends.
CONTACT = "https://github.com/libussa/beets-ui"
KEPT = 3 * 24 * 3600  # Seconds a push service keeps one for a browser that is off
PLANNING = timedelta(minutes=2)  # The worker plans a new lookup well within this
TITLES = {
    "needs_review": "Import needs a review",
    "duplicate": "Possible duplicate",
    "failed": "Import failed",
    "imported": "Imported",
}

Topic = Literal["review", "missed", "imported"]
Key = Annotated[str, Field(pattern=r"^[\w-]{16,120}=*$")]


class Keys(BaseModel):
    p256dh: Key
    auth: Key


class Subscription(BaseModel):
    endpoint: Annotated[str, Field(pattern=r"^https://\S+$", max_length=2000)]
    keys: Keys


class Browser(BaseModel):
    """What one browser wants to hear about, and how to reach it."""

    subscription: Subscription
    topics: list[Topic]


def topic(row, now):
    """What to tell about an attempt as it is now, if anything."""
    if not row["current"] or row.get("set_aside") or not row["updated"]:
        return None  # A historical skip has no time.
    if row["status"] == "imported":
        return "imported" if row["decision"] == "automatic" else None
    if row["status"] not in ATTENTION or row["retry_at"]:
        return None
    planned = row["reason"] in ("provider_failure", "interrupted")
    if planned and now - row["updated"] < PLANNING:
        return None
    return "missed" if row["reason"] in ("missed", "possible_match") else "review"


def message(rows):
    """One notification for all of these, which are either imported or not."""
    names = [" — ".join(filter(None, (r["artist"], r["title"]))) for r in rows]
    names = [name or r["source"].rsplit("/", 1)[-1] for name, r in zip(names, rows)]
    done = rows[0]["status"] == "imported"
    page = "#activity" if done else "#inbox"
    if len(rows) > 1:
        title = f"{len(rows)} " + ("albums imported" if done else "imports need you")
        more = [f"and {len(rows) - 3} more"] if len(rows) > 3 else []
        body = "\n".join([name[:150] for name in names[:3]] + more)
        return {"title": title, "body": body, "url": page}
    [row] = rows
    missed = row["reason"] in ("missed", "possible_match")
    title = "Download was never imported" if missed else TITLES[row["status"]]
    body = names[0][:300]
    if done and row["unanswered"]:
        body += f"\n{row['unanswered']} did not answer"
    return {"title": title, "body": body, "url": f"{page}/{row['id']}"}


class Push:
    """Remember the browsers and what they were told, across restarts."""

    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        with lock, db:
            for table in ("settings (name", "browsers (endpoint"):
                db.execute(
                    f"CREATE TABLE IF NOT EXISTS {table} TEXT PRIMARY KEY, body TEXT)"
                )
        self.vapid = Vapid02()
        if pem := self.read("push_key"):
            self.vapid = Vapid02.from_pem(pem.encode())
        else:
            self.vapid.generate_keys()
            self.write("push_key", self.vapid.private_pem().decode())
        # It would refuse the path in the address above, which the standard allows.
        self.vapid.conf = {"no-strict": True}
        point = self.vapid.public_key.public_numbers()
        raw = b"\4" + point.x.to_bytes(32, "big") + point.y.to_bytes(32, "big")
        self.key = b64urlencode(raw)
        told = self.read("push_told")
        self.told = told and set(json.loads(told))

    def read(self, name):
        query = "SELECT body FROM settings WHERE name = ?"
        with self.lock:
            row = self.db.execute(query, (name,)).fetchone()
        return row and row[0]

    def write(self, name, body):
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO settings VALUES(?, ?)", (name, body)
            )

    def browsers(self):
        with self.lock:
            rows = self.db.execute("SELECT body FROM browsers").fetchall()
        return [Browser.model_validate_json(body) for (body,) in rows]

    def subscribe(self, browser):
        """Keep the choice of one browser. Without a topic, forget the browser."""
        endpoint = browser.subscription.endpoint
        with self.lock, self.db:
            self.db.execute("DELETE FROM browsers WHERE endpoint = ?", (endpoint,))
            if browser.topics:
                self.db.execute(
                    "INSERT INTO browsers VALUES(?, ?)",
                    (endpoint, browser.model_dump_json()),
                )

    def news(self, rows, now):
        """What there is to tell since the last look. The first look only takes
        note, so nobody hears about what is there already."""
        wanted = {row["id"]: row for row in rows if topic(row, now)}
        told = self.told
        if told == wanted.keys():
            return []
        self.write("push_told", json.dumps(sorted(wanted)))
        self.told = set(wanted)
        if told is None:
            return []
        return [row for key, row in wanted.items() if key not in told]

    async def tell(self, rows, now):
        sending = []
        for browser in await asyncio.to_thread(self.browsers):
            chosen = [row for row in rows if topic(row, now) in browser.topics]
            for done in (False, True):
                if some := [r for r in chosen if (r["status"] == "imported") == done]:
                    sending.append(self.send(browser, message(some)))
        await asyncio.gather(*sending)

    async def post(self, browser, text):
        """Hand one notification to the push service of the browser. Returns what
        is wrong, if anything: the status it answers, or the name of an error."""
        try:
            await asyncio.to_thread(
                webpush,
                browser.subscription.model_dump(),
                json.dumps(text),
                vapid_private_key=self.vapid,
                vapid_claims={"sub": CONTACT},
                ttl=KEPT,
                timeout=10,
            )
            return None
        except Exception as error:  # noqa: BLE001 - one browser must not stop others
            response = getattr(error, "response", None)
            problem = type(error).__name__ if response is None else response.status_code
        if problem in (404, 410):  # The browser gave its subscription up.
            gone = browser.model_copy(update={"topics": []})
            await asyncio.to_thread(self.subscribe, gone)
        # The rest of the address would let others send to this browser.
        host = urlsplit(browser.subscription.endpoint).hostname
        log.warning("Could not send a notification through %s (%s)", host, problem)
        return problem

    async def send(self, browser, text):
        for wait in (0, 5, 30):
            await asyncio.sleep(wait)
            problem = await self.post(browser, text)
            again = isinstance(problem, str) or problem == 429 or (problem or 0) >= 500
            if not again:
                return

    async def test(self, endpoint):
        """Send one now, also to a page in use. Returns whether that worked, or
        None for a browser that is not known."""
        for browser in await asyncio.to_thread(self.browsers):
            if browser.subscription.endpoint == endpoint:
                text = {"title": "Notifications work", "body": "This is a test."}
                text |= {"url": "", "always": True}
                return not await self.post(browser, text)
        return None
