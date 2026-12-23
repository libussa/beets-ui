"""Test-only MusicBrainz responses, read from a catalog file."""

import json
from pathlib import Path

from beets import plugins
from beets.autotag import AlbumInfo, TrackInfo
from beets.metadata_plugins import get_metadata_source
from beetsplug._utils.requests import HTTPNotFoundError


class OfflinePlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.source = None  # A search beside the imports
        self.register_listener("pluginload", self.install)
        self.register_listener("import_task_start", self.start)

    def install(self):
        self.mb = get_metadata_source("MusicBrainz")
        self.mb.get_search_response = self.search
        self.mb.album_for_id = self.lookup
        self.mb.mb_api.get_json = self.links

    @property
    def catalog(self):
        return json.loads(Path("/config/catalog.json").read_text())

    def start(self, task):
        self.source = Path(task.paths[0].decode()).name

    def links(self, url, params):
        """The answer about addresses, which has no list when it was asked for one."""
        assert url.endswith("/ws/2/url") and params["inc"] == "release-rels"
        known = self.catalog.get("links", {})
        if known == "error":
            raise ConnectionError("controlled provider outage")
        found = [
            {"resource": page, "release_relations": [{"release": {"id": key}}]}
            for page in params["resource"]
            if (key := known.get(page.rpartition("/")[2]))
        ]
        if len(params["resource"]) > 1:
            return {"urls": found}
        if not found:
            raise HTTPNotFoundError
        return found[0]

    def search(self, params):
        ids = self.catalog["search"].get(self.source or "None", [])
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
            tracks=[TrackInfo(data_source="MusicBrainz", **t) for t in data["tracks"]],
        )
