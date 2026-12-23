# Beets 2.15.0 import proof

**Scope** — Flat album directories. Run from the repository root with Bash
and Docker. The script pulls the pinned LinuxServer image if needed. Both
commands keep logs and disposable data under the printed, ignored
`.bench/proof/` directory. The stock and custom sessions run in separate processes.

Generate synthetic FLACs and test the full decision flow without private data.

```bash
proof/run.sh
```

The optional replay compares stock quiet imports with the plugin on fresh
copies of a local test library. The fixtures are private and excluded from
Git. Skip this step on a fresh clone. Replay requires an offline
`.bench/compose.yaml` service named `beet` with `originquery`, source folders
mounted read-only at `/downloads`, and the following inputs.

- `.bench/seed/{music,config}` with a disposable single-album library and
  Beets configuration for copying files.
- `.bench/seed/fixtures.json` with one entry per source. Each entry supplies
  the folder name in `source`, MusicBrainz release ID in `release`, track
  count in `tracks` and a boolean `seeded` marking the existing album.
- `.bench/conductor/releases.json` with cached MusicBrainz release responses
  keyed by release ID.

```bash
proof/run.sh replay
```

## Evidence

Before replay, stock `beet import -q /downloads` with networking disabled
reported three MusicBrainz errors and three skips, exited zero and left only
the original album and four items. To reproduce this slow negative control
with the optional replay fixtures, use a fresh copy.

```bash
(
  set -eu
  work=$(mktemp -d "$PWD/.bench/stock.XXXXXX")
  cp -a --reflink=auto .bench/seed/{music,config} "$work/"
  docker compose -f .bench/compose.yaml run --rm -T \
    -v "$work/config:/config" -v "$work/music:/music" \
    beet import -q /downloads >"$work/stock.log" 2>&1
)
```

The replay uses one controlled search result per source. Only release
details came from a live lookup. Both runs use sequential processing and
disable automatic LastGenre lookups. The offline provider in [offline.py](offline.py)
leaves Beets in charge of ranking, mapping, tagging and file operations.

| Tracks | Recommendation | Distance | Session result |
| --- | --- | --- | --- |
| 4 | strong | 0.02381 | Intercepted REMOVE. Full SQL dump and all file hashes unchanged |
| 6 | strong | 0.10338 | Imported despite a previous skip |
| 11 | strong | 0.04215 | Imported successfully |

[The private checks](bench.py#L61) compare originquery state at start, actual
search filters, choices and distances. Originquery removed its task state at
choice. Release and date matched the origin values. The eleven-track search
used a shorter artist string in both runs and included catalog number instead
of format. Relative paths and file hashes matched for 21 tagged FLACs,
three covers and three YAML companions.

[The synthetic checks](synthetic.py#L122) observed a medium recommendation
at distances 0.225 and 0.300. Beets skipped it and imported the next strong
album. Stock quiet `--search-id` still skipped the second candidate alone
(low). Explicit acceptance in a fresh process applied it. Database IDs,
on-disk tags, scrubbed unknown fields and per-track FLAC audio signatures
verified the result. A missing release and changed source each stayed out
of the library. Repeating the successful automatic job yielded no task and
identical rows and files. A controlled connection failure, empty results,
weak skip and success all exited zero with distinct evidence.

No assertions remain failing. Initial fixture setup required signed PCM
and resolving relative database paths under the music directory.

## Command and evidence

[review.py](review.py#L68) uses a serial ImportSession per source. A source
is a single directory name under the separate read-only downloads mount.
Inside the configured bench, the two command forms are `beet review SOURCE ...`
and `beet review --accept UUID --fingerprint SHA256 SOURCE`. The latter
rechecks filenames and file bytes, restricts search IDs and returns only
the matching MusicBrainz candidate from `choose_match`.

Each `/config/events.jsonl` record has `source`, `fingerprint` and `event`.
Start includes the requested ID. Choice includes the action, reason,
recommendation and ranked release IDs, distances, penalties and track
mappings. A choice of APPLY can still lead to `duplicate` with existing
album IDs and configured policy. Only `album_imported` supplies the resulting
album ID and release. Separate events flag `source_changed`, `no_task` and
`provider_failure`. See Beets `importer/stages.py:230–231,273–282,416–426`
and `importer/tasks.py:488–532` for event order.

## Limits

This tests completed-job replay with Beets incremental history, which is
path-based. A missing task alone cannot prove success. Crashes between writes,
concurrent edits, multi-album sources, live search ranking, Discogs and
remote enrichment remain untested. Provider classification covers lookup
connection/request errors with `raise_on_error` enabled. Other errors propagate.
Same-file reimports bypass Beets duplicate detection (`importer/tasks.py:580–593`).
Keep downloads separate from the library. This proof does not authorize or
enable unattended imports.
