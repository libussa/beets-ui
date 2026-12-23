# Read-only album reports

One feed and one UI database per library. The API has no Beets dependency or
command endpoint. Keep reports private. They contain paths, tags and artwork.
Mount only the feed read-only into the UI, never the Beets configuration,
library database or download tree. There is no built-in authentication.

## Exercise the integration locally

Run from the repository root. Start a fresh, offline Beets 2.15.0 container
with the pinned proof image and synthetic files. The check asserts a weak
skip, a provider outage, an empty result, a successful import and a duplicate skip, then checks
the album snapshot and historical skips. All output stays in the ignored
bench. No live watcher, plugin or service is changed.

```bash
observer/check.sh
```

Substitute the printed directory below. Use a fresh DB when changing feeds.
With a built frontend the same process serves the UI at the root.

```bash
BEETS_UI_FEED=.bench/observer.XXXXXX/config/inbox BEETS_UI_DB=.bench/observer.XXXXXX/ui.sqlite uv run --locked uvicorn backend.app:app
```

For the API tests, use a private temporary directory.

```bash
mkdir -p .bench/pytest && TMPDIR="$PWD/.bench/pytest" uv run --locked python -m pytest -q
```

To inspect an existing serial [proof](../proof/README.md) run, convert its
log once into a **new** directory. Use that directory as the feed with its
own DB. A proof log lacks timestamps, source tags and artwork. Line numbers
preserve attempt order. A no-task event does not establish a new attempt.

```bash
uv run --locked python -m backend.proof_feed .bench/proof/run.XXXXXX/config/events.jsonl .bench/proof/run.XXXXXX/feed
```

## Beets side

[The check](../observer/check.py) demonstrates loading the inbox plugin
from a read-only mount of the observer directory. The plugin runs inside
Beets. It writes one JSON file per album attempt in `BEETS_UI_FEED`
(default `/config/inbox` there), atomically replacing that file with its
full updated history. Keep this directory available during UI downtime.
The plugin does not change choices, duplicate handling, locking or watcher
policy. **An existing remove policy can still remove albums.** Use disposable
bench data and a skip policy for testing. Live integration requires separate
approval.

The plugin observes matching and choice. It records source tags, the
presence of origin.yaml, ranked candidates, track mappings and penalties.
File tags are read again from disk, because a plugin such as originquery
can replace the in-memory tags before matching. Origin values come from a
fixed list of album fields. Nothing else in origin.yaml is reported, and
an unreadable file counts as present with no values. Each penalty carries
its share of the distance, so the shares add up to the total. Reports
from v0.1 stay readable and leave the missing comparison data unknown.
The file signature uses audio and origin filenames, sizes and modification
times. It is a change hint, unsuitable for authorizing actions. Only an
`album_imported` callback with its own task's album supplies a receipt.
Duplicate skips are identified on the final import event, with a fresh
lookup of matching library IDs. Stock Beets can log provider errors and
still exit successfully. With one lookup active, a Beets 2.15 metadata
plugin error followed by a skip with no candidates is recorded as a
provider failure. The observer retains no log text. When the evidence is
ambiguous, empty results leave provider status unknown.

The optional watcher reporter is demonstrated in the same check. For one
flat directory, run the following in a disposable Beets environment before
the wait. Use a fresh ID for every invocation and pass it in the environment
of subsequent reports and the normal Beets process.

```bash
BEETS_UI_ATTEMPT=$(/lsiopy/bin/python /observer/inbox.py waiting /downloads/Weak) && export BEETS_UI_ATTEMPT
```

Report the queue transition after the wait.

```bash
/lsiopy/bin/python /observer/inbox.py queued
```

After the process exits, use `finished` for zero exit status or `failed` for
a command error. Neither turns a skip into a success. Without these reports
a terminated process may remain at the last observed stage. Ignored is
supported in the feed and demo only. A skip is never an ignore decision.

```bash
/lsiopy/bin/python /observer/inbox.py finished
```

Run the following separately in the isolated Beets environment to publish
the latest 24 additions by added time then ID, plus any historical skips.
Omit both options to publish only additions. Each snapshot replaces the
previous snapshot, so supply the same log on each refresh to retain skips.

```bash
beet inbox-snapshot --skip-log /config/skips --downloads /downloads
```

The snapshot reads plain Beets `skip PATH` and `duplicate-skip PATH` lines
for absolute directories under the downloads root. It checks files directly
in each directory. A missing source stays uncertain. A current release ID
or exact album artist and title match yields a possible match only. The
snapshot never imports or retries anything. It copies recognizable JPEG
and PNG covers up to 8 MiB. Embedded art is not extracted.

## API and limits

The UI process defaults to `.bench/feed`, `.bench/ui.sqlite` and `web/dist`
(`BEETS_UI_FEED`, `BEETS_UI_DB`, `BEETS_UI_STATIC`). `BEETS_UI_DEMO=1` uses
only invented in-memory examples. Use a single Uvicorn worker.

- `GET /api/state` returns the latest snapshot and retained attempts. The
  most recent observation per source path is current. Earlier attempts stay
  in Activity. An undated historical skip never supersedes an observed task.
- `GET /api/events` sends a revision on connection and on change. Fetch
  state again on each message. The server polls the feed every two seconds.
- `GET /api/art/{name}` serves hash-named covers from the feed only.

Health reports observation times and feed/database errors. It cannot prove
watcher liveness. A malformed update leaves the last valid record in SQLite.
This small deployment scans the feed directory and returns the full
history. It has no automatic retention policy. The tested scope is quiet
album imports, one flat directory per release. Singletons, grouped albums
sharing a path, interrupted writes on the Beets host, and concurrent
library changes are outside that verification.
