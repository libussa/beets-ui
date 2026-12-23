# Album reports and the import worker

One feed and one UI database per library. The API has no Beets dependency.
Its one command goes to the optional worker below. Keep reports private. They contain paths, tags and artwork.
Mount only the feed read-only into the UI, never the Beets configuration,
library database or download tree. There is no built-in authentication.

## Exercise the integration locally

Run from the repository root. Start a fresh, offline Beets 2.15.0 container
with the pinned proof image and synthetic files. Worker checks run beside it
in their own containers. The observer check asserts a weak
skip, a provider outage, an empty result, a successful import and a duplicate skip, then checks
the album snapshot and historical skips. All output stays in the ignored
bench. No live watcher, plugin or service is changed.

```bash
observer/check.sh
```

Substitute the directory printed for `check.py` below. Use a fresh DB when changing feeds.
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
fixed list of album fields. An import also reports the same fields as
stored in the library, and the time the newest audio file was written. That
is usually the end of the download, unless something set the file times.
Nothing else in origin.yaml is reported, and
an unreadable file counts as present with no values. Each penalty carries
its share of the distance, so the shares add up to the total. Reports
from v0.1 stay readable and leave the missing comparison data unknown.
The file signature uses audio and origin filenames, sizes and modification
times. It is a change hint, unsuitable for authorizing actions. Only an
`album_imported` callback with its own task's album supplies a receipt.
Duplicate skips are identified on the final import event, with a fresh
lookup of matching library IDs. Stock Beets can log provider errors and
still exit successfully. With one lookup active, a Beets 2.15 error
from MusicBrainz followed by a skip with none of its candidates is recorded
as a provider failure. An error of another provider is not. Candidates of other providers stay visible. The
observer retains no log text. When the evidence is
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
a terminated process may remain at the last observed stage. A skip is never
an ignore decision. Only the UI records those.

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

## Import a reviewed album

[worker.py](../observer/worker.py) is a second plugin in the observer
directory. `beet worker` serves private HTTP operations. They accept a
listed MusicBrainz release for a reported attempt, import its files as they
are, or match its source again. It needs the `inbox` plugin, and this configuration.

```yaml
plugins: inbox worker
worker:
  host: 127.0.0.1
  port: 8338
  lock: /config/import.lock
```

- **Lock** — Name the file the watcher already locks with `flock`, reached
  through the same mount. The worker refuses to start if it is missing. A
  different file would let both import at once. A manual `beet import`
  takes no lock.
- **Token** — Set the same `BEETS_UI_WORKER_TOKEN` for the worker and the UI.
- **Network** — Set `BEETS_UI_WORKER` on the UI to the worker's address. For
  containers, set `host` to `0.0.0.0` and share an internal network that
  holds only these two. Never publish the port.

The attempt report is the only record. An attempt can be followed once,
by an import or a new match, and a repeated request returns the same answer.
Each import runs in its own Beets process under the lock, because
some plugins finish their work on exit. Once the release is fetched, the
worker hashes every file in the source and compares the album fields and
track mapping with the review. Any difference returns to review. A change
between that hash and the copy is not detected.

The import always copies, or reflinks if configured. It ignores `move`,
`delete`, `link`, `hardlink` and the convert plugin's `delete_originals`, so
downloads stay as they are. A duplicate returns to review, whatever
`duplicate_action` says, until you
[choose what happens to it](#keep-or-replace-a-duplicate). A source that library
entries already name is refused, because Beets would replace them.

As-is keeps the tags on disk, read again after the lookup because plugins
such as originquery replace them in memory. Beets leaves them unwritten, but
other plugins and `set_fields` still apply. The confirmation and the
duplicate check use the album Beets would store, which can be Various
Artists. An album without a title is refused, because every other one would
count as its duplicate.

The observer records that hash when a task stays for review, which reads the
whole source once. Reports without it cannot be accepted, such as
historical skips. Match them again to get a fresh review. Sources with links
never qualify.

Matching again can load one named MusicBrainz release instead of searching.
It then becomes a candidate to review and accept like any other. The
`match.ignored` and `match.required` settings do not apply to a release named
this way or accepted, since they would hide it.

Matching again skips every album, whatever the match, and leaves the library
and Beets' import history alone.

A failed lookup is repeated after 10 minutes, then 1, 6 and 24 hours, like
matching again. When it was the watcher's own lookup that failed, such a
repeat imports a strong MusicBrainz match, with the checks of an accepted
release. If a file changed during the lookup, it waits for review instead.
A weak match, a duplicate or a strong match from another provider
waits for review. So does any album the user already had a review of, or
loaded a release for, even when the watcher reads it again. The report says which applies as `auto_import`. Set
`worker.retry_minutes` to other delays, or `[]` to turn this off. Requests
from the UI go first and start the count again. One failed try holds back
the others for the first delay, so an outage is not met by every album. The
worker writes the next time to the report as `retry_at`. An import that
failed is never repeated, to keep its review.

Ignoring an album in the UI holds back its automatic lookups. Deferring it
holds them until that time. The UI sends this as a private `hold` operation
and repeats it until the report shows the same `hold`, so a worker that was
down catches up. After a start or a pause, automatic lookups wait up to a
minute for that. One that is due is only queued once the watcher is idle,
since a queued one can no longer be set aside.
The worker does not watch held files. A change shows once Beets reads the folder again.

Pausing makes the worker hold the watcher's lock itself, so the watcher needs
no change and keeps its queue. The worker runs requests under the lock it
holds. It keeps a `paused` file in the feed, takes the lock again after a
restart, and reports no missed downloads until `missed_minutes` after
resuming. It checks for a free lock twice a second, so a watcher needs a gap
between two imports, such as its settle time. When the worker stops, the lock
is free and the watcher goes on. `GET /pause` says whether the worker holds
the lock, so the UI can tell a pause that holds from one that does not yet.

Discs of one album are treated as one source, whether inside an album folder
or beside each other, such as `Album CD1` and `Album CD2`. Beets joins
sibling folders whose names differ from a digit on. The worker also expects
short, distinct disc numbers, so that years or sample rates do not count. If the watcher took one
disc alone, matching it again reviews all of them together. That never happens
automatically. If Beets already imported one disc as an album of its own, the
others are refused as duplicates until you remove it. A new, missing or
changed disc returns the album to review. After an import, each disc is also
recorded in Beets' incremental history, when that is enabled.

Imported tracks carry the attempt in a `beets_ui_attempt` library attribute,
never in the files. An import is reported as successful only
when that album has every matched track, copied and readable. A stop signal
lets the current import finish. After a crash, the next start also checks
that the tags were written, and reports an unknown outcome when the evidence
is gone. A request that had not started is marked interrupted and is not
replayed, apart from the automatic lookups above.

**A partial import needs manual cleanup.** Beets adds the album before it
copies files, so its entries can still name the original download. Until it
is gone, the worker refuses to match or import that source again. Remove
the album without `-d`, which would delete those files. Copies already made
stay in the music directory.

```bash
beet remove -a id:ALBUM_ID
```

## Find missed downloads

A watcher that only reacts to new folders loses those that land while it is
stopped. Name the download folders, as Beets sees them, to look for them.
This is off by default.

```yaml
worker:
  downloads: [/downloads]
  missed_minutes: 60
```

The worker looks when it starts and then every `missed_minutes`. It reports
an album folder that has not changed for that long, unless a report, a
historical skip or Beets' incremental history already names it. Set it longer
than the watcher takes to start an import. The check reads folders and tags,
never imports, and reports nothing while an import runs.

These wait in the inbox as `missed`, or as `possible_match` with albums of
the same release, or the same artist and title. Match them to continue.
Without incremental history or a snapshot of old skips, the first run also
reports everything imported or skipped before the observer.

[missed.py](../observer/missed.py) groups discs like Beets, and leaves out
links and loose files in the download folder itself.

The same check settles imports outside the worker that ended without a
result, such as one killed halfway. After `missed_minutes` without news it
reports a failure, so the album can be matched again or cleaned up. This also
works without `downloads`. An import you run by hand and leave waiting that
long is reported too, until it continues.

An import can be matched again once its album is deleted. The UI offers this
for albums deleted there, for example to choose another release.

## Keep or replace a duplicate

Importing a reported duplicate needs an answer about the album already in
the library. `/accept` and `/as-is` then take `"existing": "keep"`, or
`"existing": {"album": ID, "revision": HASH}` to replace that album as it was
shown. `GET /files/JOB` reads the audio quality of the download from disk,
to compare with `/albums/ID`. It names files that Beets cannot read, which
an import leaves out, under `unread`.

A watcher only reports a duplicate for review with `duplicate_action: skip`.
Reports from before this release need a new match first. If an album you were
not shown is a duplicate as well, the download returns to review.

Both albums are in the library until a replacement is done:

1. The worker checks that the old album is unchanged and can be deleted.
2. It imports the new album beside it and checks every file, as for any
   other import.
3. It then deletes the old album, with all the checks
   [described below](#delete-an-album), if the new one is still complete.

Beets' own `remove` policy deletes the old files before it copies the new
ones, so the worker never uses it. If anything fails or stops before step 3,
the old album stays. After a crash the worker does not go on by itself, and
you delete the old album from the library.

Both need separate folders, as a new cover would overwrite the old one. The
path format must contain `%aunique{}`, which Beets' default has. It can add
nothing when the new release lacks the field that tells them apart, and the
worker then imports nothing. After a replacement, the folder keeps the suffix
that `%aunique{}` gave it until you run `beet move`.

## Browse the library

The worker also answers `GET /albums`, `/albums/ID` and `/albums/ID/art`,
with the same token. [library.py](../observer/library.py) opens the database
read-only for each request, so browsing cannot change it and needs no lock.
Every word of a search must match the artist, title, year or a single track,
ignoring accents. It is plain text, not a Beets query. A search over 60,000
tracks took under half a second on the bench.

An album whose import is still running can already be listed.

## Check the library

`POST /scan` starts one scan beside the imports, and `GET /scan` returns
whether it runs and the last result. [scan.py](../observer/scan.py) reads the
database through the same read-only connection and lists the music directory.
It takes no lock. It looks again before calling a file missing, and passes
over unused files that changed within `missed_minutes`, as an import may
still be working on them. The result is kept in the feed as `scan`.

- **Incomplete** — Compares the tracks with the totals in their tags. It
  asks no provider, so it knows track numbers but no titles. An album
  without totals is only counted. With `per_disc_numbering` off, a disc that
  is absent as a whole shows as track numbers. When a repeated number makes
  the total right, the absent one is listed as not certain.
- **Duplicates** — Groups albums with the same release, the same artist and
  title, or the same MusicBrainz release group. The last are often editions
  kept on purpose. A name shared by albums of different release groups does
  not count. Discogs albums have no usable group, so only their release and
  name are compared. Copies of one release are a group of their own, and are
  listed again among the other editions of the album.
- **Unused files** — Lists audio anywhere and all files in folders without an
  album. Other files beside an album are only counted. Hidden files and
  folders are skipped, and links to folders are not followed.
- **Missing disk** — If no file of the library is found, it reports an error
  and keeps the previous result.

## Repair an album

`POST /cover` and `POST /find` take `{"album": ID}`, and `GET /repairs/ID`
returns what became of them. [repair.py](../observer/repair.py) keeps that in
the feed until the worker restarts.

- **Cover** — Runs the `fetchart` plugin for one album, under the lock and
  with your configured sources. It never replaces a cover. It refuses when
  another album uses the folder, as both would use one file name.
- **Download** — Searches `worker.downloads`, and the folders of earlier
  imports there, without the lock. A download fits when it has at least 60%
  of the album's tracks, by title or position and by length. It helps when it
  has a file that is gone, or more tracks than the library.
- **Review** — A download that helps is matched again and reported as a
  duplicate of the album. Nothing is imported or deleted until you
  [replace the album](#keep-or-replace-a-duplicate). The folder of the new
  copy can get a suffix, as with any replacement.

## Refresh the metadata of an album

`POST /refresh` takes `{"album": ID}` and looks up the release beside the
imports. `GET /refresh/ID` returns the preview, and `POST /retag` with
`{"album": ID, "preview": PREVIEW_ID}` writes it under the lock.
[refresh.py](../observer/refresh.py) keeps the preview in the feed until the
worker restarts.

- **Compared** — The new release with the library, and all tags that Beets
  would write with those in each file. Beets writes every tag of a file at
  once, so this includes edits by other programs.
- **Tracks** — Matched by release track, recording, then title. A track the
  release does not have keeps its metadata.
- **Kept** — A field that the provider leaves empty, as on import. Also the
  length and the cover address, and genres with
  their style when `lastgenre` is enabled.
- **Written** — Only the values in the preview, without another lookup, and
  only to files whose tags change. If anything differs from the preview by
  then, nothing is written. With `import.write: no` only the library changes.
- **Refused** — When a file is gone, outside the music directory, read-only,
  or linked from elsewhere, as that would change the other copy.
- **Interrupted** — Each file and its track are saved together. Look again to
  see what is left. Files are never moved. `beet move` does that.

## Delete an album

`POST /delete` takes `{"album": ID, "revision": HASH}`. The hash comes from
the album's details and covers its tracks, paths, sizes and modification
times. [removal.py](../observer/removal.py) checks it again under the lock,
so an album that changed since you saw it is not deleted.

Beets then removes it, like `beet remove -a -d id:ID`. That deletes any file
the library names, so the worker first refuses when a file resolves outside
the music directory, is inside a reported download, belongs to another album
or cannot be deleted. It never deletes a folder that still holds other
files. It cannot recognize a download inside the music directory that was
never reported.

If deleting stops halfway, the album stays in the library with the files it
lost shown as missing. Delete it again to finish. A request that had not
started when the worker stopped is not carried out later.

With `import.incremental`, Beets skips a folder it imported before, even once
the album is gone. Without it, the watcher can import the download again. To
bring an album back, run this under the lock.

```bash
beet import -I /downloads/ALBUM
```

## API and limits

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
- `GET /api/library` searches the library through the worker. It takes `q`,
  `format`, `sort` (`added`, `artist` or `year`), `offset` and `limit`.
  `GET /api/library/{id}` adds the tracks, folders and size of one album,
  and `GET /api/library/{id}/art` its cover.
- `GET /api/scan` returns the last library check. `POST /api/scan` starts one
  and needs the same header as the import requests.
- `GET /api/library/{id}/repairs` returns the repairs asked for, and
  `POST /api/library/{id}/repairs/cover` or `/find` asks for one, with the
  same header.
- `GET /api/library/{id}/refresh` returns the metadata preview, `POST` makes
  one, and `POST /api/library/{id}/refresh/apply` takes its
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
