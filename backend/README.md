# HTTP API of the UI

The browser is its only client. It has no login, so keep it behind a proxy that
asks for one. It does not depend on Beets. What it asks of Beets goes to the
[worker](../worker/README.md).

The UI process defaults to `.bench/feed`, `.bench/ui.sqlite` and `web/dist`
(`BEETS_UI_FEED`, `BEETS_UI_DB`, `BEETS_UI_STATIC`). `BEETS_UI_DEMO=1` uses
only invented in-memory examples. Use a single Uvicorn worker.

- `GET /api/state` returns the latest snapshot and retained attempts. The
  most recent observation per source path is current. Earlier attempts stay
  in Activity. An undated historical skip never supersedes an observed task.
  `paused` is what the user asked for. `importer` is `held` when the worker
  holds the watcher back, `free` when it does not and `down` without an answer.
- `GET /api/events` sends a revision on connection and on change. Fetch
  state again on each message. The server polls the feed every two seconds.
- `POST /api/jobs/{id}/accept` takes `{"release": UUID}` and requires an
  `X-Beets-UI` header, which other sites cannot send. It returns the new
  attempt, or 404 when no worker is configured.
- `POST /api/jobs/{id}/as-is` and `POST /api/jobs/{id}/retry` need the
  same header and answer the same way. Only the latter takes an optional
  `{"release": UUID}` to load.
- `POST /api/jobs/{id}/decision` takes `{"choice": "ignored"}`, `"deferred"`
  or `null` to restore, with the same header. It works on the current
  attempt of a source that needs attention, without a worker. The state
  then carries `set_aside` on that attempt. Decisions live only in the UI
  database. They match file names, sizes and modification times, so touching
  a file also brings an album back. So does a first scan of a source that
  had no such record when it was set aside.
- `POST /api/pause` takes `{"paused": true}` or `false` with the same header.
  The state shows `paused` once the worker has done so.
- `GET /api/push` returns the public key that a browser subscribes with.
  `POST /api/push` takes `{"subscription": …, "topics": […]}` with the same
  header. The topics are `review`, `missed` and `imported`, and none turns it
  off. `POST /api/push/test` takes the `{"endpoint": …}` of one of them, and
  answers 502 when its push service cannot be reached or refuses.
  What was there before the first start is never told. The database
  holds the private key and the subscriptions.
- `GET /api/library` searches the library through the worker. It takes `q`,
  `format`, `sort` (`added`, `artist` or `year`), `offset` and `limit`.
  `GET /api/library/{id}` adds the tracks, folders and size of one album,
  and `GET /api/library/{id}/art` its cover.
- `GET /api/scan` returns the last library check. `POST /api/scan` starts one
  and needs the same header as the import requests.
- `GET /api/library/{id}/repairs` returns the repairs asked for, and
  `POST /api/library/{id}/repairs/cover` or `/find` asks for one, with the
  same header.
- `GET /api/library/{id}/refresh` returns the metadata preview, and `POST`
  makes one. With `{"switch": true}` it is of the same release on
  MusicBrainz. `POST /api/library/{id}/refresh/apply` takes its
  `{"preview": ID}`. Both need the same header.
- `POST /api/library/{id}/delete` takes the `{"revision": HASH}` shown with
  the album and needs the same header as the import requests. The outcome
  appears under `removals` in the state.
- `GET /api/art/{name}` serves hash-named covers from the feed only.

Health reports observation times and feed/database errors. It cannot prove
watcher liveness. A malformed update leaves the last valid record in SQLite.
This small deployment scans the feed directory and returns the full
history. It has no automatic retention policy. The tested scope is quiet
album imports, one flat directory per release. Singletons, grouped albums
sharing a path, interrupted writes on the Beets host, and concurrent
library changes are outside that verification.
