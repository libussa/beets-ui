"""Test-only MusicBrainz responses, read from a catalog file."""

import json
from pathlib import Path

from beets import plugins
from beets.autotag import AlbumInfo, TrackInfo
from beets.metadata_plugins import get_metadata_source


class OfflinePlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("pluginload", self.install)
        self.register_listener("import_task_start", self.start)

    def install(self):
        self.catalog = json.loads(Path("/config/catalog.json").read_text())
        self.mb = get_metadata_source("MusicBrainz")
        self.mb.get_search_response = self.search
        self.mb.album_for_id = self.lookup

    def start(self, task):
        self.source = Path(task.paths[0].decode()).name

    def search(self, params):
        ids = self.catalog["search"][self.source]
        if ids == "error":
            raise ConnectionError("controlled provider outage")
        return [{"id": key} for key in ids]

    def lookup(self, key):
        data = self.catalog["releases"].get(key)
        if not data:
            return None
        if data == "error":
            raise ConnectionError("controlled provider outage")
        return AlbumInfo(
            album_id=key,
            data_source="MusicBrainz",
            artist=data["artist"],
            album=data["album"],
            year=data.get("year"),
            tracks=[TrackInfo(**t) for t in data["tracks"]],
        )
