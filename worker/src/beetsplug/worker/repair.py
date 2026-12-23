"""Repairs the user asks for on one album: fetch its cover, or find the download
that still has its missing tracks. Finding only reads, and leads to a review."""

import os
from pathlib import Path

from beets import plugins
from beetsplug.worker.jobs import Refused
from beetsplug.worker.library import letters, located
from beetsplug.worker.missed import albums, read_all
from beetsplug.worker.removal import others
from beetsplug.worker.tasks import COVER, FIND, tell, told

CLOSE = 3  # Seconds that two copies of a track can differ in length
ENOUGH = 0.6  # Share of the album's tracks that a download must have


def read(album):
    return {"cover": told(f"{COVER}{album}"), "find": told(f"{FIND}{album}")}


def covered(lib, album):
    return bool(album.artpath) and located(lib, album.artpath).is_file()


def coverable(lib, key):
    """The album, if a cover can be fetched without touching another album."""
    album = lib.get_album(key)
    if not album:
        raise Refused("unknown_album")
    if covered(lib, album):
        raise Refused("has_cover")
    if not fetcher():
        raise Refused("no_fetchart")
    first = album.items().get()
    folder = first and located(lib, first.path).parent
    if not folder or not folder.is_dir():
        raise Refused("folder_missing")
    real = os.path.realpath(folder)
    if any(
        os.path.realpath(located(lib, p).parent) == real for p in others(lib, album)
    ):
        raise Refused("shared_folder")
    return album


def fetcher():
    return next((p for p in plugins.find_plugins() if p.name == "fetchart"), None)


def cover(lib, request):
    """Let Beets fetch the cover. Runs in its own process, holding the lock."""
    key, _, token = request.rpartition("-")

    def say(status, **fields):
        tell(key, status, id=token, **fields)

    say("running")
    try:
        album = coverable(lib, int(key.removeprefix(COVER)))
    except Refused as error:
        say("failed", reason=str(error))
        return
    folder = located(lib, album.items().get().path).parent
    found = fetcher().art_for_album(album, [folder])
    if not found:
        say("not_found")
        return
    # Beets would delete a file of that name, such as one it found too small.
    target = Path(os.fsdecode(album.art_destination(os.fsencode(found.path))))
    if target.exists() and not target.samefile(os.fsdecode(found.path)):
        say("failed", reason="file_in_the_way")
        return
    album.set_art(os.fsencode(found.path))
    album.store()
    say("done" if covered(lib, album) else "failed")


def same(track, other):
    """Whether two files hold the same track, by title or place, and length."""
    apart = abs((track.length or 0) - (other.length or 0))
    if apart > CLOSE:
        return False
    title = letters(track.title)
    place = (track.disc or 1, track.track)
    return bool(title and title == letters(other.title)) or bool(
        apart < 1 and track.track and place == (other.disc or 1, other.track)
    )


def compare(tracks, audio):
    """The tracks of the album that these files have."""
    rest, found = read_all(audio), []
    for track in tracks:
        if match := next((item for item in rest if same(track, item)), None):
            rest.remove(match)
            found.append(track)
    return found


def find(lib, album, downloads, known=()):
    """The best download for an album and whether it helps, or None. It helps with
    a file that is gone, or when it has more tracks than the library."""
    tracks = list(album.items())
    gone = {t.id for t in tracks if not located(lib, t.path).is_file()}
    title = letters(album.album)

    def weigh(places):
        best = None
        for folders, audio in places:
            found = compare(tracks, audio)
            if len(found) < ENOUGH * len(tracks):
                continue
            back = len(gone & {track.id for track in found})
            more = max(len(audio) - len(tracks), 0)
            score = (back, more, len(found))
            if not best or score > best[0]:
                best = score, folders
        return best and (best[1], bool(best[0][0] or best[0][1]))

    places = list(albums(downloads))
    sure = [p for p in places if {*map(str, p[0])} & {*known}]
    named = [p for p in places if len(title) > 2 and title in letters(str(p[0][0]))]
    result = weigh([*sure, *(p for p in named if p not in sure)])
    if result and result[1]:
        return result

    # The folder can have any name, so look at one file in each.
    def hinted(audio):
        first = read_all(audio[:1])
        return first and any(same(track, first[0]) for track in tracks)

    tried = [*sure, *named]
    rest = weigh([p for p in places if p not in tried and hinted(p[1])])
    return rest if rest and (rest[1] or not result) else result
