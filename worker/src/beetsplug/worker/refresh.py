"""Bring the metadata of one album up to date with its release, and its files up
to date with the library. The user sees every change first.

The preview keeps the new values in the feed, and only those are written. Beets
writes all tags of a file at once, so the preview compares all of them.
"""

import json
import os
from collections import Counter
from pathlib import Path

from beets import config, plugins
from beets.autotag import Recommendation
from beets.autotag.match import _add_candidate, _recommendation, _sort_candidates
from beets.autotag.source import Source
from beets.library import FileOperationError, Item, ReadError
from beets.metadata_plugins import get_metadata_source
from beetsplug._utils.requests import HTTPNotFoundError
from beetsplug.worker.jobs import Refused
from beetsplug.worker.library import letters, located
from beetsplug.worker.tasks import REFRESH, tell, told

LINKS = 50  # Discogs releases to ask MusicBrainz about at once
BUSY = ("looking", "queued", "running")
# Beets measures the length itself, and a provider can change the address of a
# cover at any time.
LEFT_OUT = ("length", "cover_art_url")


def read(album):
    """The last preview, or what became of it, without the values to write."""
    last = told(f"{REFRESH}{album}")
    return {"refresh": last and {k: v for k, v in last.items() if k != "values"}}


def readied(lib, key):
    """The album and its tracks, if its files can be written safely."""
    album = lib.get_album(key)
    items = list(album.items()) if album else []
    if not items:
        raise Refused("unknown_album")
    if not album.mb_albumid:
        raise Refused("no_release")
    root = Path(os.fsdecode(lib.directory)).resolve()
    for item in items:
        path = located(lib, item.path)
        if not path.is_file():
            raise Refused("files_missing")
        # Writing would change the other name of the file too, such as a download.
        if path.is_symlink() or path.stat().st_nlink > 1:
            raise Refused("linked_files")
        if not path.resolve().is_relative_to(root):
            raise Refused("outside_library")
        if not os.access(path, os.W_OK):
            raise Refused("not_writable")
    return album, items


def provider(album):
    """Where its release is from. Older albums do not say, nor do those with an ID
    in their tags that Beets did not look up."""
    item = album.items().get() or {}
    return album.get("data_source") or item.get("data_source") or "MusicBrainz"


def lookup(album):
    """The release as its provider has it now."""
    source = get_metadata_source(provider(album))
    if not source:
        raise Refused("no_provider")
    try:
        # The wrapper in Beets would report an outage as a missing release.
        info = source.album_for_id(album.mb_albumid)
    except Exception as error:
        raise Refused("provider_failure") from error
    if not info:
        raise Refused("release_missing")
    plugins.send("albuminfo_received", info=info)
    return info


def linked(releases):
    """The MusicBrainz releases that link to each of these Discogs releases."""
    api = get_metadata_source("MusicBrainz").mb_api
    page = "https://www.discogs.com/release/"
    found = {}
    for start in range(0, len(releases), LINKS):
        some = releases[start : start + LINKS]
        try:
            answer = api.get_json(
                f"{api.api_root}/url",
                params={"resource": [page + k for k in some], "inc": "release-rels"},
            )
        except HTTPNotFoundError:  # None of them
            continue
        # A single one comes without a list around it.
        for url in answer.get("urls", [answer]):
            relations = url.get("release_relations", [])
            if ids := [relation["release"]["id"] for relation in relations]:
                found[url["resource"].removeprefix(page)] = ids
    return found


def counterpart(album, items):
    """The release on MusicBrainz for an album that has one of Discogs, as Beets
    would match it, and whether MusicBrainz itself says they are the same."""
    mb = get_metadata_source("MusicBrainz")
    if not mb:
        raise Refused("no_provider")
    if provider(album) != "Discogs":
        raise Refused("not_discogs")
    # The IDs are of Discogs, and Beets would count each one as a difference.
    own = {"mb_albumid": "", "mb_trackid": "", "mb_releasetrackid": ""}
    items = [item.copy() for item in items]
    for item in items:
        item.update({**own, "data_source": "MusicBrainz"})
    source, found = Source.from_items(items), {}
    # Otherwise an outage looks like a missing release. No import runs in here.
    config["raise_on_error"] = True
    try:
        ids = linked([album.mb_albumid]).get(album.mb_albumid, [])
        if ids:
            infos = [mb.album_for_id(key) for key in ids]
        else:
            infos = mb.candidates(items, source.artist, source.name, source.va_likely)
        for info in filter(None, infos):
            plugins.send("albuminfo_received", info=info)
            _add_candidate(source, found, info)
    except Exception as error:
        raise Refused("provider_failure") from error
    matches = _sort_candidates(found.values())
    # Without that word it takes a match that Beets would import by itself.
    sure = ids or _recommendation(matches) == Recommendation.strong
    if not matches or not sure:
        raise Refused("not_on_musicbrainz")
    if matches[0].extra_items or not ids and matches[0].extra_tracks:
        raise Refused("tracks_differ")
    return matches[0], bool(ids)


def pair(items, tracks):
    """Match tracks by what identifies them, from the surest to the weakest. Only
    a value that occurs once on each side counts."""

    def place(track):
        return track.get("disc") or 1, track.get("track")

    def title(track):
        return letters(track.get("title"))

    rules = (
        lambda t: t.get("mb_releasetrackid"),
        lambda t: t.get("mb_trackid") and (t["mb_trackid"], place(t)),
        lambda t: t.get("mb_trackid"),
        lambda t: title(t) and (title(t), place(t)),
        title,
    )
    pairs, items, tracks = {}, list(items), list(tracks)
    for rule in rules:
        mine, theirs = Counter(map(rule, items)), Counter(map(rule, tracks))
        by = {rule(track): track for track in tracks}
        for item in [*items]:
            value = rule(item)
            if value and mine[value] == theirs[value] == 1:
                pairs[item.id] = by[value]
                items.remove(item)
                tracks.remove(by[value])
    return pairs


def values(items, info, pairs=None):
    """The new fields of the album and of each track the release has. As with an
    import, a field that the provider leaves empty keeps its value."""
    left_out = set(LEFT_OUT)
    if any(plugin.name == "lastgenre" for plugin in plugins.find_plugins()):
        # It replaced the genres on import. The style belongs to them, as Beets
        # swaps the two for Discogs.
        left_out |= {"genres", "style"}

    def kept(data):
        return {k: v for k, v in data.items() if k not in left_out}

    if pairs is None:
        tracks = [track.merge_with_album(info) for track in info.tracks]
        pairs = pair(items, tracks)
    if not pairs:
        raise Refused("no_track_matches")
    return {
        "album": kept(info.item_data),
        "items": {str(key): kept(data) for key, data in pairs.items()},
    }


def same(old, new):
    if isinstance(old, float) and isinstance(new, float):
        return abs(old - new) < 0.01  # Tags hold fewer decimals.
    # Files can hold an empty tag for a list.
    old, new = ([*filter(None, v)] if isinstance(v, list) else v for v in (old, new))
    return old == new or not old and not new


def text(value):
    """A value to show, or None when it is empty."""
    if isinstance(value, list | tuple):
        value = "; ".join(map(str, value))
    return str(value) if value else None


def changed(model, new):
    """Set the new fields. Returns what differed, by field."""
    old = {field: model.get(field) for field in new}
    model.update(new)
    return {
        field: old[field] for field in new if not same(old[field], model.get(field))
    }


def apply(lib, album, items, new):
    """Set the new values in memory. Returns every change to the library and the
    files, with equal ones of several tracks together."""
    writes = config["import"]["write"].get(bool)
    rows = {}

    def row(field, library, value, file=None, written=False):
        return field, text(library), text(value), text(file), written

    for number, item in enumerate(items):
        stored = changed(item, new["items"].get(str(item.id), {}))
        tags = {}
        if writes:
            try:
                file = Item.from_path(os.fsencode(located(lib, item.path)))
            except ReadError as error:
                raise Refused("unreadable_file") from error
            fields = Item._media_tag_fields
            tags = {f: file[f] for f in fields if not same(file[f], item[f])}
        for field in sorted({*stored, *tags}):
            value = item.get(field)
            old = stored.get(field, value)
            found = row(field, old, value, tags.get(field), field in tags)
            rows.setdefault(found, []).append(number)
    everywhere = {found[:3] for found in rows if len(rows[found]) == len(items)}
    changes = [(*found, numbers) for found, numbers in rows.items()]
    for field, old in changed(album, new["album"]).items():
        found = row(field, old, album.get(field))
        if found[:3] not in everywhere:
            changes.append((*found, []))  # Of the album only
    kinds = ("field", "library", "value", "file", "written", "tracks")
    return [dict(zip(kinds, change, strict=True)) for change in changes]


def names(items):
    return [
        {"disc": i.disc or None, "track": i.track or None, "title": i.title or None}
        for i in items
    ]


def preview(lib, key, token, switch=False):
    """Look up the release, or the one to switch to, and compare. This changes
    nothing."""
    album, items = readied(lib, key)
    more = {}
    if switch:
        match, sure = counterpart(album, items)
        info = match.info
        pairs = {i.id: t.merge_with_album(info) for i, t in match.mapping.items()}
        new = values(items, info, pairs)
        more["switch"] = {
            "release_id": info.album_id,
            "distance": float(match.distance),
            "linked": sure,
        }
    else:
        new = values(items, lookup(album))
    new = json.loads(json.dumps(new))  # As the write will read them
    listed = names(items)
    unmatched = [n for n, i in enumerate(items) if str(i.id) not in new["items"]]
    changes = apply(lib, album, items, new)
    tell(
        f"{REFRESH}{key}",
        "ready" if changes else "same",
        id=token,
        tracks=listed,
        unmatched=unmatched,
        changes=changes,
        values=new,
        **more,
    )


def run(lib, request):
    """Write what the preview showed. Runs in its own process, holding the lock."""
    key, _, token = request.rpartition("-")
    seen = told(key)
    if not seen or seen["id"] != token or seen["status"] != "queued":
        return

    def say(status, **fields):
        tell(key, status, id=token, **fields)

    say("running")
    album_id = int(key.removeprefix(REFRESH))
    try:
        album, items = readied(lib, album_id)
        if (
            names(items) != seen["tracks"]
            or apply(lib, album, items, seen["values"]) != seen["changes"]
        ):
            raise Refused("album_changed")
    except Refused as error:
        say("failed", reason=str(error))
        return
    rewritten = {n for c in seen["changes"] if c["written"] for n in c["tracks"]}
    for number, item in enumerate(items):
        if number in rewritten:
            try:
                item.write()
            except FileOperationError:
                say("failed", reason="write_failed")
                return
        item.store()
    # Otherwise it copies its fields to every track, also those left as they were.
    album.store(inherit=False)
    # Some formats, and plugins such as zero, do not keep every tag.
    album = lib.get_album(album_id)
    left = apply(lib, album, list(album.items()), seen["values"])
    say("done", left=sorted({change["field"] for change in left}))
