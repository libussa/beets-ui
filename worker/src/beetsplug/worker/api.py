"""The private HTTP API that the UI calls, and a download client for one part."""

import hmac
import json
import re
import sqlite3
from datetime import datetime
from functools import partial
from http.server import BaseHTTPRequestHandler
from importlib.metadata import PackageNotFoundError, version
from urllib.parse import parse_qs, parse_qsl, urlsplit
from uuid import UUID

from beets import logging
from beetsplug.worker import library, refresh, repair
from beetsplug.worker.jobs import Refused, files
from beetsplug.worker.session import DECISIONS

log = logging.getLogger("beets")

try:
    VERSION = version("beets-ui-worker")  # As it started, not as installed since
except PackageNotFoundError:
    VERSION = None  # Loaded from a folder


def exact(value, kind):
    if type(value) is not kind:  # A bool is no album ID.
        raise TypeError
    return value


def existing(value):
    """What happens to the album that a duplicate is already in the library as."""
    if value in (None, "keep"):
        return value
    album, revision = exact(value["album"], int), exact(value["revision"], str)
    return {"album": album, "revision": revision}


def held(value):
    if value is None:
        return None
    until = value["until"]  # None holds them for good.
    if until and not datetime.fromisoformat(until).tzinfo:
        raise ValueError
    return {"until": until}


def named(value):
    """A release to load, as an ID or a link, and its provider. Beets reads the
    links. Another provider can mistake a MusicBrainz ID for one of its own."""
    if value is None:
        return None, None
    try:
        return str(UUID(exact(value, str))), "MusicBrainz"
    except ValueError:
        if not re.fullmatch(r"https?://\S{1,500}", value):
            raise
        return value, None


def arguments(operation, body):
    """What the worker needs for one operation. Raises on anything unexpected."""
    match operation:
        case "scan":
            return ()
        case "pause":
            return (exact(body["paused"], bool),)
        case "cover" | "find":
            return (exact(body["album"], int),)
        case "refresh":
            return exact(body["album"], int), exact(body.get("switch", False), bool)
        case "retag":
            return exact(body["album"], int), exact(body["preview"], str)
        case "delete":
            return exact(body["album"], int), exact(body["revision"], str)
        case "hold":
            return exact(body["job"], str), held(body["hold"])
        case "accept":
            release = exact(body["release"], str)
            provider = exact(body.get("provider", "MusicBrainz"), str)
            old = existing(body.get("existing"))
            return exact(body["job"], str), release, provider, old
        case "as-is" if not body.get("release"):
            old = existing(body.get("existing"))
            return exact(body["job"], str), None, None, old
        case "retry" if not body.get("existing"):
            return exact(body["job"], str), *named(body.get("release"))
    raise ValueError


def announced(body):
    """The folder of a finished download, as a form, which a shell can send."""
    [folder] = parse_qs(body.decode(), strict_parsing=True, errors="surrogateescape")[
        "folder"
    ]
    if not folder.startswith("/") or "\0" in folder:
        raise ValueError
    return (folder,)


def handler(worker, token, limited=None):
    actions = {
        **{name: partial(worker.request, name) for name in DECISIONS},
        "scan": worker.scan.start,
        "pause": worker.pause,
        "hold": worker.hold,
        "delete": worker.delete,
        "cover": worker.cover,
        "find": worker.find,
        "refresh": worker.refresh,
        "retag": worker.retag,
        "import": worker.watcher.announce,
    }

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def allowed(self, *more):
            given = self.headers.get("Authorization", "").encode()
            known = [f"Bearer {name}".encode() for name in (token, *more) if name]
            return any(hmac.compare_digest(given, name) for name in known)

        def do_GET(self):
            if not self.allowed():
                return self.reply(401, error="unauthorized")
            url = urlsplit(self.path)
            try:
                if url.path.startswith("/files/"):
                    answer = files(url.path.removeprefix("/files/"))
                elif url.path.startswith("/repairs/"):
                    answer = repair.read(int(url.path.removeprefix("/repairs/")))
                elif url.path.startswith("/refresh/"):
                    answer = refresh.read(int(url.path.removeprefix("/refresh/")))
                elif url.path == "/pause":
                    watcher = worker.watcher
                    answer = {"held": bool(worker.held), "version": VERSION}
                    answer["watch"] = watcher and watcher.state()
                elif url.path == "/scan":
                    answer = worker.scan.read()
                else:
                    params = dict(parse_qsl(url.query))
                    answer = library.get(worker.lib, url.path, params)
            except (ValueError, TypeError, OverflowError):
                return self.reply(400, error="invalid_request")
            except (sqlite3.Error, OSError) as error:
                log.warning(f"Could not read the library ({type(error).__name__})")
                return self.reply(503, error="library_unavailable")
            if not answer:
                return self.reply(404, error="not_found")
            if isinstance(answer, dict):
                return self.reply(200, **answer)
            data, kind = answer
            self.send(200, "image/" + kind.replace("jpg", "jpeg"), data)

        def do_POST(self):
            operation = self.path.removeprefix("/")
            if not self.allowed(*[limited] * (operation == "import")):
                return self.reply(401, error="unauthorized")
            try:
                size = int(self.headers.get("Content-Length", 0))
                # An encoded path is up to three times as long as the path.
                most = 16384 if operation == "import" else 1024
                if operation not in actions or not 0 < size < most:
                    raise ValueError
                body = self.rfile.read(size)
                if operation == "import":
                    given = announced(body)
                else:
                    given = arguments(operation, json.loads(body))
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, error="invalid_request")
            try:
                attempt = actions[operation](*given)
                # A client that announces a known download did nothing wrong.
                known = operation == "import" and not attempt
                self.reply(200 if known else 202, attempt=attempt)
            except Refused as error:
                self.reply(409, error=str(error))
            except OSError:
                self.reply(503, error="unreadable")

        def reply(self, status, **body):
            self.send(status, "application/json", json.dumps(body).encode())

        def send(self, status, kind, data):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler
