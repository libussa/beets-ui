# beets UI

An import inbox for one Beets library. Beets keeps running separately. The
web service reads reports, stores history in SQLite and streams updates to
the browser. It has no access to Docker or your music. With the optional
worker it can ask Beets to import an album you reviewed. Without it, you
can still set albums aside, which changes nothing in Beets.

## Run locally

To explore all inbox states without a Beets installation, run the demo
from the repository root and open [localhost:8000](http://127.0.0.1:8000).
Demo mode uses invented albums in memory and ignores the feed and SQLite
database.

```bash
BEETS_UI_DEMO=1 docker compose up --build
```

To view your own reports, follow the [worker guide](worker/README.md)
and start the UI with the report directory at `.bench/feed` or set
`BEETS_UI_FEED` to its path. A new installation starts empty.

```bash
docker compose up --build
```

Compose binds to loopback. Set `BEETS_UI_PORT` to change the host port.
The normal service mounts `BEETS_UI_FEED` read-only and stores history in the
project's `state` volume. Use a separate Compose project and feed per library.
The service has no login. Keep it private behind Traefik and oauth2-proxy.

## Install

Each release has an image, `ghcr.io/libussa/beets-ui`, and a package with the
plugins for Beets, [beets-ui-worker](worker/README.md). Use the same version of
both. The image tag `latest` is the last release and `edge` the main branch.
The [Compose file](compose.yaml) shows the settings of the image. It listens on
port 8000 and runs as user 1000.

## Inspect imports

- **Inbox** shows the latest attempt for each source. Open an album to
  inspect the outcome, source, timeline and available candidates. Percentages
  show similarity derived from Beets distance. The line below names where the
  release differs from your files, most costly first. A value that the file
  tags or the origin file agree with is left out. Expand a release to compare
  it with the file tags and origin metadata, see how many points each
  difference costs, and check matched, missing and extra tracks. Highlighted
  rows are the fields Beets penalized. It scores the tags used for matching,
  which can include origin values and your configured preferences. Links open the release page or a
  prefilled MusicBrainz search. **Beets evidence** holds the raw report.
- **Import this release** appears on MusicBrainz candidates when the worker
  is configured and the reviewed files can be verified. Confirm it, then
  follow the outcome at the top of the page. A changed source or release
  returns to review, and an album already in the library is never replaced.
- **Import as-is** brings in an album without choosing a release, using the
  tags on disk. It has the same checks as importing a release, so an album
  already in the library is refused. Old skips need **Match again** first.
- **Match again** repeats the search for an album that needs attention, also
  with the worker. It refreshes the review and never imports, even when the
  new match is strong. Use it after a failed lookup, a changed source or an
  old skip. The worker also repeats a failed lookup by itself, up to four
  times over about a day. The album shows when the next try is due. If only
  the failed lookup kept the watcher from importing it, a strong MusicBrainz
  match is then imported. A weak match or a duplicate waits for you.
  Discs in folders beside each other are reviewed as one album, even if the
  watcher took them one by one.
- **Use a release link** loads one MusicBrainz release that the search did not
  offer. Paste its link or ID, compare it with your files, then import it. It
  replaces the listed candidates until you match again.
- **Ignore** hides an album until its audio files or `origin.yaml` change.
  **Defer for a week** also brings it back after seven days. Repeat attempts
  on the same files stay hidden, unless one leaves a partial import or an
  unknown outcome. Find both in their own tabs and use **Move back to
  inbox** to restore one, or **Move back all** for those listed. No worker is needed. With one, its automatic
  lookups also stop until then. Nothing is deleted, and the watcher can
  still import the album if it sees the folder again.
- **Activity** retains earlier attempts and successful imports. Filter by
  status or press `/` to search. Open the header indicator for feed errors
  and the last observed import and snapshot times. A connected browser
  cannot establish whether the watcher is running.
- **Library** shows every album, newest first, as covers in one of three
  sizes or as a list. The browser remembers the choice. Search by artist,
  album, year or track, and filter by format. Open an album for its tracks,
  quality, size and folder, and to see how it was imported. This reads the
  library through the worker. Without it, the page shows up to 24 albums
  from the latest snapshot.
- **Library check**, the last button in the Library toolbar, scans for missing
  files, incomplete albums, duplicate albums, missing covers and files that
  the library does not use. Open a duplicate to compare both albums side by
  side, then open the one to delete. A scan changes nothing. The last result stays until you scan again,
  so an album you have since fixed is still listed.
- **Repairs** appear in the details of an album that lacks something.
  **Fetch a cover** lets Beets look for one with its fetchart plugin.
  **Find the download** looks through your downloads for the files that are
  gone or the tracks it never had. If one helps, compare it and replace the
  album. The old one is deleted only after the new files are checked.
- **Update metadata**, in an album's details, looks up its release again and
  shows what differs from the library and from the tags in the files, also
  where another program changed them. **Write these changes** then writes
  exactly that. Files and folders keep their names. There is no undo, so
  restore a backup to go back.
- **Where it came from**, in an album's details, shows the download folder,
  when its files were written, when and how it was imported, and its album
  tags before and after. An open import has the same under **Source
  details**. Anything that was not recorded at the time shows as unknown.
- **Delete album**, at the end of an album's details, removes it from the
  library and its files from disk, after you confirm. The original download
  is not touched. Logs and other files that Beets does not track stay, and
  are listed with the result. **Activity** keeps a list of deletions.

**Pause imports**, under the header indicator, makes new downloads wait until
you resume. An import that is running finishes first. What you ask for in the
UI still runs, automatic retries do not. The pause survives a restart of the
worker, but holds nothing while the worker is down. The notice says when a
pause does not hold yet or any more. An import you start by
hand under the watcher's lock waits as well.

An import that has not reported for 30 minutes shows a **notice**, since others
may wait for it. Nothing is stopped automatically.

A **missed download** is one that landed while the watcher or Beets was
stopped. The worker can look for them and put them in the inbox to match and
review. It never imports them by itself. **Match all** looks up everything
that was never matched, one after the other.

To **undo an import**, delete its album, then open the import in **Activity**
and match it again.

A **duplicate** can be compared with the album in the library: format, bit
depth, sample rate, size, tracks and edition. Keep the existing album, keep
both, replace the old one, or defer. Replacing deletes the old album from
disk only after the new files are checked.

The [worker guide](worker/README.md) covers the report directory,
snapshot command and optional watcher events. The passive observer
leaves existing duplicate policy unchanged. A live policy of `remove` can
still replace albums. Nothing in this release installs a watcher or changes
an existing Beets installation. The [worker guide](worker/README.md#import-a-reviewed-album)
covers the lock, network and token it needs. What comes
next is in [PLAN.md](PLAN.md).

## Develop and test

Use uv, which brings its own Python 3.15, and Node 22.12 or newer. From the repository
root, install and build the frontend.

```bash
npm --prefix web --cache "$HOME/.cache/npm" ci
```

```bash
npm --prefix web --cache "$HOME/.cache/npm" run build
```

Serve the built site and API together. For hot reload, run the Vite dev
server in another terminal. It proxies the API to port 8000.

```bash
BEETS_UI_DEMO=1 uv run --locked uvicorn backend.app:app
```

```bash
npm --prefix web --cache "$HOME/.cache/npm" run dev
```

Run the backend tests with disposable SQLite databases.

```bash
uv run --locked pytest -q
```

Build the worker package and check it offline in the Beets image named in
[its Dockerfile](worker/checks/Dockerfile). The checks include changed sources
and imports killed at each stage. Name parts to run only those, and set `JOBS`
to run fewer at once.

```bash
worker/checks/check.sh
```

Each part prints its folder. The reports of `inbox` make a feed to look at.

```bash
BEETS_UI_FEED=.bench/checks.XXXXXX/config/inbox BEETS_UI_DB=.bench/checks.XXXXXX/ui.sqlite uv run --locked uvicorn backend.app:app
```

With the frontend built, install the Playwright browser if it is missing.

```bash
web/node_modules/.bin/playwright install chromium
```

Run desktop and mobile checks. Playwright starts an isolated demo on port
17925 and shuts it down after the tests.

```bash
uv run --locked npm --prefix web --cache "$HOME/.cache/npm" test
```

## Release

Every push to `main` is checked and published as `edge`. For a release, set the
version of the worker package and commit it. Then push a tag with the same
version, which publishes the image and the package.

```bash
uv version --project worker --bump minor
```

```bash
git tag v0.9.0
```
