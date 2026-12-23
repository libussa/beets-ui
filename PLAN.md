# Beets UI

Build a standalone import inbox and library manager for **one Beets library per
UI deployment**. A second library gets a separate deployment, worker and state.
Do not build a library selector, shared multi-library database or cross-library
jobs.

**Status** — Everything up to v0.5 and the four features of
[v1.0](#v10--maintain-one-library) are built and in use since December
2026. What is left for v1.0 is listed there: use it on real albums, restore a
backup once, and [productionize](#productionize). See the [run
instructions](README.md) and the [worker guide](worker/README.md).

## How it works with Beets

A first proof ran Beets 2.15.0 against generated FLACs and controlled provider
answers. It settled these points, which the [checks](worker/checks/check.sh) cover
since.

- Beets keeps matching, ranking, tagging and file operations. A custom
  `ImportSession` with `choose_match()` and `get_duplicate_action()` makes the
  choices, and listeners record what happens. There is no terminal scraping
  and no process that waits for a browser.
- `--search-id` only restricts the search. Stock quiet import still skips a
  weak release that was asked for, so the session accepts it explicitly.
- The choice event comes before duplicate handling. A choice is provisional
  until Beets reports `album_imported`.
- Beets can exit with success after a provider failure, an empty result, a
  skip or an import. Only the events tell them apart.
- These are internal APIs. Check them again for every Beets version.

Keep real music, metadata, credentials and database files out of Git.

## Operating model

### Import assumptions

A watcher can run `beet import -q` on a completed download after waiting for
optional origin metadata. Beets decides whether the match is strong enough.
A distance is not a probability. A successful command can still skip an
album, and a previous skip can refer to an album imported later. Reconcile
historical skips with current source files and library evidence before
offering actions. Never automatically replay the entire incoming directory.

### Agreed boundaries

- Keep Beets in its own existing environment, independently usable
  from the CLI. Preserve the current watcher initially. Route new imports
  through the integration once validated. Keep automatic imports working
  during UI downtime by persisting pending events on the Beets side.
- Run a small worker alongside Beets. Only Beets performs matching, tagging,
  file operations and library mutations. Serialize UI and watcher mutations
  under the same lock. Never write directly to the live Beets database.
- The standalone web service owns review state, activity and history. It needs
  no Beets installation, Docker socket, SSH, writable music mount or duplicate
  Beets configuration. Keep the worker private. Expose typed operations by
  source or album ID, never arbitrary shell commands or client-supplied paths.
- Use Traefik and oauth2-proxy for access control. No app login or roles.
  Keep mutation requests protected against cross-site submission. Do not
  expose the worker or unprotected service ports publicly.
- Default duplicates to review. Preserve the download when deleting library
  files. Keep playback, acquisition, playlists and Beets administration out of
  scope.

### Proposed implementation

v0.1 uses React, TypeScript, Vite and plain CSS. FastAPI serves the built
assets, SQLite stores application state and server-sent events notify clients
of changes. Docker Compose packages the UI. A passive Beets plugin publishes
atomic reports to a directory mounted read-only by the UI. Keep the future
command channel separate from this feed.

Track source identity and content changes separately from import attempts. A
source can yield multiple album tasks. Record timestamps, status, reason,
candidate evidence, chosen release, decision origin, and resulting album IDs.
Make event replay idempotent. Persist explicit ignore and deletion decisions
so repeat scans do not resurrect unchanged downloads. Revalidate stale
decisions under the write lock.

## Delivery order

### v0.1 — See what happened

**Verified locally.** [The observer check](worker/checks/inbox_check.py) exercises
quiet imports and watcher reports. An offline replay captured one duplicate
and two imports with artwork. A restart with an empty feed recovered all
three attempts from SQLite. The passive observer does not intercept an
existing remove policy. The worker's own session protects duplicates.

- Make **Inbox** the default view, focused on items needing attention. Add
  **Activity** for successful jobs, errors, timestamps and importer health.
- Display waiting, queued, matching, importing, needs review, duplicate,
  failed, imported and ignored states. Distinguish missing origin metadata,
  an ambiguous match, no candidates and technical failures.
- Show artwork, source metadata, format, track count, recommendation and
  available candidates. Include a recent additions view. Reconcile existing
  skips conservatively.
- Verify a skipped task never appears as imported and a UI restart recovers
  pending reviews. Observe the existing watcher first.

### v0.2 — Resolve imports

**Done** — Comparison of file tags, origin metadata and candidates, with
weighted penalties, track mapping, provider links and MusicBrainz searches.

Accepting a reviewed release of any source in Beets through a private HTTP
worker, [verified](worker/checks/worker_check.py) against repeats, changed sources,
duplicates and imports killed at each stage. Matching a source again,
including historical skips, for a fresh review that never imports by itself.
Loading a release by link or ID when the search did not offer it. Repeating
failed lookups automatically, with growing delays and a limit. These import
a strong match when the watcher would have.
Importing an album as it is when no release fits, with the same checks.
Reviewing discs in sibling folders as one album.
Ignoring a source until its files change, or deferring it for a week. The UI
stores both and works without the worker.

**Decision** — `beet worker` is a plugin command with a small HTTP API, not a
command directory. A request made while Beets is down fails at once instead
of running unexpectedly later. Outcomes return through the report feed.

- Compare source tags and origin metadata with ranked candidates. Highlight
  track mapping, durations, missing tracks, year, country, label, catalog
  number and edition. Explain the score using available Beets penalties.
- Link to candidate releases and prefilled MusicBrainz searches by artist,
  album and catalog number. Accept a release UUID or release URL, preview it
  and require confirmation. Beets alone ranks the sources, so Discogs results
  can be accepted like those of MusicBrainz.
- Support select, retry matching, import as-is, ignore without deleting, and
  defer. Retry transient provider failures with bounded backoff. Route
  duplicates to review before any replacement.
- Verify one pending decision does not block later automatic imports and a
  repeated submission cannot apply the same choice twice.

### v0.2.1 — Integrate and validate

**Done** — Ignore and defer also hold back the worker's
automatic lookups. v0.3 can set aside a deleted album's source the same way.

The stock Beets container ran the worker as a service beside `web`, with the
server's plugin list and import policy. The UI image reached it over an
internal network. Reviewed and automatic imports worked under the shared
lock, automatic ones also while the UI was down. Provider responses were
offline. Real Discogs candidates have since been shown on the server. The
Discogs plugin has imported a release from a canned response, but not yet one
from the live service, which needs a token.

- **Duplicates** — With `duplicate_action: remove`, a watcher import replaced
  an album and the report said only that it was imported. Use `skip`, which
  sends it to review.
- **Known gap** — The observer does not notice when only Discogs fails. The
  album is then reported as a weak or missing match and is not retried.

### v0.3 — Browse and delete (first complete release)

**Done** — The library view with covers and list, search, a
format filter and recent additions first. Album details with tracks,
quality, size, folders and links to and from the import. It replaces the
separate view of recent additions.

Deleting an album after confirmation, [verified](worker/checks/worker_check.py)
against changed albums, shared and foreign files, failures and kills
halfway. Beets' incremental history keeps the download dismissed. Extra
files such as logs stay and are reported, unless Beets' `clutter` setting
covers all that is left in the folder. Then they go with it. These files must:

- be named in the confirmation;
- stop the deletion when one appears, changes or is gone since then;
- stop it when one is inside a known download;
- all stay when one belongs to another album.

- Add **Library** with artwork grid and compact list, artist/album/track
  search, filters and configurable last X albums sorted by `added-`, then
  `id-`. Distinguish library additions from job history. Link both ways.
- Show track details, audio quality, total size, paths, provider links and
  provenance. Confirm deletion with artist, title, track count, size and
  explicit source preservation.
- Recheck album ID, membership and paths within the music root. Use Beets'
  album removal equivalent to `beet remove -a -d id:<album-id>`. Verify
  database removal and managed files, report leftovers or partial failures,
  and record the result. Never recursively delete an arbitrary directory.
- Test that the source, unrelated files and other albums survive and the
  unchanged download stays dismissed on the next scan.

### v0.4 — Compare duplicates

**Done** — A duplicate is shown beside the album in the
library, with its quality, tracks, edition, size and date. Keep the
existing album, keep both, replace it, or defer. A replacement deletes the
old album only after the new files are checked,
[verified](worker/checks/worker_check.py) against kills, damaged copies, shared
folders and reused IDs.

- **Policy** — A watcher import only waits for this choice with
  `duplicate_action: skip`.
- **Known gap** — After a replacement, the folder keeps the suffix from
  `%aunique{}`, and untracked files stay in the old folder.

Compare releases side by side by format, bit depth, sample rate, track list,
edition/master, size and date added. Offer keep existing, explicitly replace,
keep both editions when paths permit, or defer. Never infer the preferable
master from sample rate alone. Verify replacement failure preserves a
recoverable original.

### v0.5 — Automate and recover

**Done, except watching** — The worker reports downloads that
landed while the watcher or Beets was stopped, for review and never for
import. It settles imports that died without a result. All albums that were
never matched can be matched at once. Undoing an import means deleting its
album, which keeps the download and lets it be matched again. The UI warns
about an import that has not reported for 30 minutes, and leaves it alone.

Imports can be paused, which makes the watcher wait on its own lock. Ignored
albums can be brought back together. There is no trash, by choice, so a
deleted or replaced album cannot be brought back.

Moving watching into the worker was postponed here. See v0.13.

### v0.13 — Watch for downloads

**Built**, and not yet used on the live server. The worker can import new
downloads, so it needs no watcher on the host. A download client can announce
each one once it is complete, with a token for nothing else. As an option, off
by default, the worker looks for them itself, and catches up on what landed
while it was down. These rules hold:

- What is there when it is first turned on is only reported. That list never
  comes from an empty or missing folder, and is not taken again when a disk
  returns.
- An import of a new download is an operation of its own. Only failed lookups
  can lead to an automatic retry, as before.
- Known, ignored and deferred downloads, and those whose album was deleted, are
  not imported again.
- The shared lock stays, for imports by hand. Use a single active watcher.

Left to do: call the worker from the script on the live server that writes
`origin.yaml` when a torrent completes, and keep its systemd service installed
but stopped until a few real downloads went through. The old script waited 2
seconds, and up to 30 for `origin.yaml`. It also imported loose files, which
the worker ignores.

### v1.0 — Maintain one library

Keep maintenance scans read-only until the user chooses an action. In this
order:

1. **Library check** — **Done.** One scan for incomplete releases, missing
   files, missing covers and files that the library does not use.
2. **Duplicate groups** — **Done.** Find albums that are in the library more
   than once. Reuse the comparison from v0.4.
3. **Repairs** — **Done.** Fetch a cover, or bring back missing tracks and
   files, for the albums the user chooses.
4. **Metadata refresh and retagging** — **Done.** Preview every change first,
   for one album at a time. This rewrites files that are already in the
   library, so it comes last.

Before calling it v1.0, also:

- Import, replace and delete a real album from the UI.
- Restore an album and the UI database from the Borg backup once.
- Finish the steps below.

### Productionize

Make the repository fit to publish, build and update without this bench.

1. **Clean the repository** — **Done.** Remove what only served the first
   proof, and anything private. Keep what the checks still use.
2. **Refactor** — **Done.** Review the code for duplication and files that do
   too much. Behaviour stays the same.
3. **Build and dependencies** — **Done.** Replace httpx with httpx2, move to
   Python 3.15, and leave no version that only a person would remember to
   update.
4. **GitHub** — **Done.** Run every
   check on each change, publish the UI image to ghcr.io, and let Dependabot
   propose grouped updates.
5. **PyPI** — **Done.** Publish the Beets
   plugins as a package, so that `pip install` replaces copying files. They
   rely on Beets internals, so the package states the Beets version it was
   tested with.

The listening backlog, keyboard review and notifications below are not part
of v1.0. Moving watching into the worker stays postponed.

## Additional features to retain

- **Listening backlog** — Show recent additions with Keep, Delete and Decide
  later. Reuse normal delete confirmation. Optionally use scrobbling history
  to distinguish unplayed albums from those already heard.
- **Import provenance** — **Done** for imports from now on, with
  album tags before and after. Track titles come from the chosen release,
  not from the files after the import. Show source directory, available download and import
  dates, original tags, selected release, automatic or manual decision and
  before/after metadata. Collect the evidence from v0.1 onward. Label missing
  historical information as unknown.
- **Explain the match** — **Done.** Show significant differences alongside similarity,
  including title, artist, duration, year, country and catalog number. Keep
  raw Beets evidence available for investigation.
- **Keyboard review** — J/K for next/previous, 1–9 for candidates, Enter for
  confirmation, M for MusicBrainz, R for retry, I for ignore and Escape for
  the inbox. Disable shortcuts in text inputs and respect confirmation dialogs.
- **Optional notifications** — Offer an opt-in daily summary of successful
  imports and outstanding reviews with a link to the inbox. No external
  messages by default.

## References

1. [Beets Web Manager](https://github.com/Iranman/beets-web-manager) for
   review evidence, library changes and cleanup ideas.
2. [Beets-Flask](https://github.com/metasauce/beets-flask) for inbox previews,
   candidate selection and undo.
3. [Beets CLI](https://beets.readthedocs.io/en/stable/reference/cli.html)
   for search IDs and removal. Verify against the pinned version.
4. Beets 2.15.0 under `/lsiopy/lib/python3.12/site-packages/beets/` —
   `ui/commands/import_/session.py:219–228,367–381`,
   `importer/session.py:169–188`, `importer/stages.py:201–231,416–426`,
   `importer/tasks.py:488–501,532` and `ui/commands/remove.py:94–118`.
   Check `beetsplug/originquery/plugin.py:138–140` for listener registration.
