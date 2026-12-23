"""Test-only MusicBrainz responses and probes for both CLI and session runs."""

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
        self.register_listener("import_task_choice", self.choice)

    def install(self):
        self.catalog = json.loads(Path("/config/catalog.json").read_text())
        self.mb = get_metadata_source("MusicBrainz")
        self.mb.get_search_response = self.search
        self.mb.album_for_id = self.lookup
        self.origin = next((p for p in plugins.find_plugins() if p.name == "originquery"), None)

    def start(self, task):
        self.source = Path(task.paths[0].decode()).name
        self.record = {"source": self.source}
        if self.origin:
            state = self.origin.tasks[id(task)]
            self.record["origin"] = {k: v.origin for k, v in state.tag_compare.items() if v.origin}

    def search(self, params):
        self.record["filters"] = params.filters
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
        if "media" in data:
            return self.mb.album_info(data)
        return AlbumInfo(
            album_id=key,
            data_source="MusicBrainz",
            artist=data["artist"],
            album=data["album"],
            year=data.get("year"),
            tracks=[TrackInfo(**t) for t in data["tracks"]],
        )

    def choice(self, task):
        if self.origin:
            assert id(task) not in self.origin.tasks
        with Path("/config/probe.jsonl").open("a") as out:
            print(
                json.dumps(
                    dict(
                        self.record,
                        action=task.choice_flag.name,
                        recommendation=task.rec.name,
                        distances=[float(c.distance) for c in task.candidates],
                    )
                ),
                file=out,
            )
