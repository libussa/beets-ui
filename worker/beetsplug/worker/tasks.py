"""Small requests about one album: a cover, a search, or a metadata refresh.

What became of the last one is kept in the feed until the worker restarts.
"""

import json

from beetsplug.inbox import FEED, now, publish

COVER, FIND, REFRESH = "cover-", "find-", "refresh-"


def tell(key, status, **fields):
    publish(key, {"status": status, "at": now(), **fields})


def told(key):
    try:
        return json.loads((FEED / key).read_bytes())
    except (OSError, ValueError):
        return None


def forget():
    """A request that a restart cut short must not look as if it still runs."""
    for kind in (COVER, FIND, REFRESH):
        for path in FEED.glob(kind + "*"):
            path.unlink()


def settle(request):
    """Report a process that ended without an answer. By then the user may have
    asked again, which is another request."""
    key, _, token = request.rpartition("-")
    last = told(key)
    if last and last["id"] == token and last["status"] in ("queued", "running"):
        tell(key, "failed", id=token)
