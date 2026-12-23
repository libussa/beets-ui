# beets UI

A web inbox and library manager for [Beets](https://beets.io). Beets imports
what it is sure about. Everything else waits here for you, with the evidence to
decide.

![The inbox, with a release compared to the files](docs/inbox.png)

- **Review imports.** See why Beets skipped an album, compare its candidates
  with your files, and import the right release or the files as they are.
- **Settle duplicates.** Compare the download with the album you have, then
  keep one or both. The old album goes only after the new files are checked.
- **Browse the library.** Search, see quality and origin, and delete albums.
- **Maintain it.** Find missing tracks, covers and duplicates, fetch what is
  missing, and preview new metadata before it is written.

Automatic imports go on while the UI is down, and it never changes a download. The
[guide](docs/guide.md) covers every part.

| Library | Duplicate |
| --- | --- |
| ![Albums as covers](docs/library.png) | ![A duplicate beside the album in the library](docs/duplicate.png) |

## Try it

The demo uses invented albums and needs no Beets. Open
[localhost:8000](http://localhost:8000).

```bash
docker run --rm -p 127.0.0.1:8000:8000 -e BEETS_UI_DEMO=1 ghcr.io/libussa/beets-ui
```

## How it works

```mermaid
flowchart LR
  D[Your download client] -->|beet import -q| B
  subgraph Beets
    B[inbox plugin] --> F[(Reports)]
    W[worker plugin]
  end
  F -->|read-only| U[beets UI]
  U -->|what you ask for| W
```

Two plugins run inside Beets. `inbox` reports every import to a folder that the
UI reads. `worker` runs what you ask for in the UI. Only Beets touches your
music and its database. The UI has access to neither.

## Install

You need Docker Compose 2.24 or newer. The example runs the
[LinuxServer image](https://docs.linuxserver.io/images/docker-beets/) of Beets.
The UI and the plugins are released together, so update both at once.

1. Create a folder with [compose.yaml](compose.yaml) and these folders. Both
   containers run as user 1000, which must own them.

   ```bash
   curl -O https://raw.githubusercontent.com/libussa/beets-ui/main/compose.yaml
   ```

   ```bash
   mkdir -p beets/inbox music downloads
   ```

2. Create a token that the UI and the worker share.

   ```bash
   echo "BEETS_UI_WORKER_TOKEN=$(openssl rand -hex 32)" > .env
   ```

3. Save this as `beets/config.yaml`, or add the same settings to yours.

   ```yaml
   plugins: musicbrainz fetchart web inbox worker
   directory: /music
   library: /config/musiclibrary.blb
   import:
     copy: yes
     incremental: yes
     duplicate_action: skip # Duplicates wait for you in the UI.
   web:
     host: 0.0.0.0
   worker:
     host: 0.0.0.0
     lock: /config/import.lock
     downloads: [/downloads] # Also reports what was never imported.
   ```

4. Start it, and open [localhost:8000](http://localhost:8000). The first start
   takes a minute or two, as it installs the plugins.

   ```bash
   docker compose up -d
   ```

5. Import an album. The lock keeps this from running beside an import of the
   UI. The next section does it for each finished download.

   ```bash
   docker compose exec -u abc beets flock /config/import.lock beet import -q "/downloads/ALBUM"
   ```

**The UI has no login.** The example only listens on this machine. To open it
to others, put it behind a proxy that asks for one, such as
[oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/). Never publish the
port of the worker, 8338.

To add it to a Beets that you run in another way, install the plugins there and
run `beet worker` as a service. The [worker guide](worker/README.md) has the
details.

### Update

Pull the images and recreate both containers. Without `--force-recreate`, the
old plugins stay in the Beets container. The UI warns when the two differ.

```bash
docker compose pull && docker compose up -d --force-recreate
```

### Import finished downloads

A strong match goes into the library, and anything else waits in the inbox.
There are two ways to get there. You can use both, but stop any other watcher.

**Let the download client say so.** It knows best when a download is complete.
Give it a token that can do nothing else, and recreate the Beets container:

```bash
echo "BEETS_UI_IMPORT_TOKEN=$(openssl rand -hex 32)" >> .env
```

Then have it run this when a download finishes, from a container on the same
Docker network. For qBittorrent, save it as a script and set *Run external
program on torrent finished* to `sh /config/import.sh "%F"`.

```sh
#!/bin/sh
# The folder as the client sees it, then as Beets does.
curl -sS --fail-with-body --retry 5 --retry-connrefused \
  -H "Authorization: Bearer TOKEN" \
  --data-urlencode "folder=/downloads/${1#/path/in/the/client/}" \
  http://beets:8338/import
```

It prints what is wrong and exits with an error when the worker refuses the
folder or the token. A folder that is known already is no error.

A download that finishes while the worker is down for longer is reported later,
as one that was never imported.

**Let the worker look for them.** Set `watch: yes` under `worker` in the Beets
configuration. It imports what is new in `downloads` once the files are still,
and catches up on what landed while it was down. Let your client move finished
albums into the folder.

What is already there when you turn it on is only reported, never imported by
itself. If the folder is empty at that time, this applies to the first download
as well.

### Get notified

The bell in the header turns on notifications for the browser you are using,
also while the page is closed. Choose any of these:

- **Imports that need you** — no strong match, a possible duplicate, or a
  failure that is not tried again.
- **Downloads never imported** — found by the check for missed downloads.
- **Automatic imports** — each album that went into the library by itself.

**Send a test** shows whether they reach you.

This needs HTTPS, or the UI on `localhost`. On an iPhone or iPad, first add the
page to the home screen. Notifications go through the push service of the
browser, such as Google's or Mozilla's, so the UI needs access to the internet.
They are encrypted, and that service cannot read them.

## Settings

The UI image takes these variables.

| Variable | Default | |
| --- | --- | --- |
| `BEETS_UI_WORKER` | none | Address of the worker. Without it, the UI only shows the reports. |
| `BEETS_UI_WORKER_TOKEN` | none | The token of the worker. |
| `BEETS_UI_FEED` | `/feed` | Folder with the reports of the `inbox` plugin. |
| `BEETS_UI_DB` | `/data/ui.sqlite` | History, decisions and who to notify. Keep `/data` in a volume. |
| `BEETS_UI_DEMO` | `0` | `1` shows invented albums instead. |

The worker reads `BEETS_UI_WORKER_TOKEN` too, and `BEETS_UI_IMPORT_TOKEN` for a
download client. Its other settings are in the Beets configuration.

| Setting | Default | |
| --- | --- | --- |
| `host`, `port` | `127.0.0.1`, `8338` | Where it listens. |
| `lock` | none | An existing file that every automatic import locks. |
| `downloads` | none | Folders to search for downloads that were never imported. |
| `missed_minutes` | `60` | How long a download must be still before it counts as missed. |
| `watch` | `no` | Import what is new in `downloads` by itself. |
| `settle_seconds` | `30` | How long a new download must be still before that. |
| `wait_for` | none | A file that lands after the music, such as `origin.yaml`. |
| `wait_seconds` | `30` | How long to wait for that file before going on without it. |
| `retry_minutes` | `[10, 60, 360, 1440]` | Waits before a failed lookup is repeated. |

## Good to know

- One UI serves one library. Run another pair for a second one.
- The plugins use internals of Beets and accept version 2.15 only.
- Beets ranks the candidates, and you can import those of every source that it
  has enabled, such as Discogs. It treats all sources alike. To prefer
  MusicBrainz, take away its penalty in `beets/config.yaml`. Its matches then
  score higher, so more of them import without a review.

  ```yaml
  musicbrainz:
    data_source_mismatch_penalty: 0
  ```

- While MusicBrainz is down, a good enough match of another source is still
  imported. Its details say so, and you can switch the album to MusicBrainz
  later.
- While Discogs is down, an album that only it has looks like one without a
  match, and is not retried.
- Deleting, replacing and rewriting tags have no undo. Keep a backup.
- Plugins such as filetote copy files that Beets does not track, and these stay
  when you delete an album. To delete them too, add them to what Beets counts as
  clutter in `beets/config.yaml`. A folder that holds anything else stays whole.

  ```yaml
  clutter: ["Thumbs.DB", ".DS_Store", "origin.yaml", "*.log", "*.cue"]
  ```


## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The license is [MIT](LICENSE).
