# Using beets UI

What each part of the UI does, and what it does to your files. See the
[README](../README.md) to install it.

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
- **Import this release** appears on every candidate when the worker
  is configured and the reviewed files can be verified. Confirm it, then
  follow the outcome at the top of the page. A changed source or release
  returns to review, and an album already in the library is never replaced this way.
- **Import as-is** brings in an album without choosing a release, using the
  tags on disk. It has the same checks as importing a release, so an album
  already in the library is refused. Old skips need **Match again** first.
- **Match again** repeats the search for an album that needs attention, also
  with the worker. It refreshes the review and never imports, even when the
  new match is strong. Use it after a failed lookup, a changed source or an
  old skip. The worker also repeats a failed lookup by itself, up to four
  times over about a day. The album shows when the next try is due. If only
  the failed lookup kept the watcher from importing it, a strong
  match is then imported. A weak match or a duplicate waits for you.
  Discs in folders beside each other are reviewed as one album, even if the
  watcher took them one by one.
- **Use a release link** loads one release that the search did not offer. Paste
  a link that Beets can read, such as one of Discogs, or a MusicBrainz ID.
  Compare it with your files, then import it. It replaces the listed
  candidates until you match again.
- **Ignore** hides an album until its audio files or `origin.yaml` change.
  **Defer for a week** also brings it back after seven days. Repeat attempts
  on the same files stay hidden, unless one leaves a partial import or an
  unknown outcome. Find both in their own tabs and use **Move back to
  inbox** to restore one, or **Move back all** for those listed. No worker is needed. With one, its automatic
  lookups also stop until then. Nothing is deleted, and the watcher can
  still import the album if it sees the folder again.
- **Activity** retains earlier attempts and successful imports. Filter by
  status or press `/` to search. Open the header indicator for feed errors
  and the last observed import and snapshot times. With
  `watch` turned on in the worker, it also says whether new downloads are
  watched, and a notice shows when they are not. The UI cannot tell whether
  a watcher of your own is running.
- **Library** shows every album, newest first, as covers in one of three
  sizes or as a list. The browser remembers the choice. Search by artist,
  album, year or track, and filter by format. Open an album for its tracks,
  quality, size and folder, and to see how it was imported. This reads the
  library through the worker. Without it, the page shows up to 24 albums
  from the latest snapshot.
- **Library check**, the last button in the Library toolbar, scans for missing
  files, incomplete albums, duplicate albums, missing covers and files that
  the library does not use. Open a duplicate to compare both albums side by
  side, then open the one to delete. It also lists the albums from Discogs
  whose release MusicBrainz links to. A scan changes nothing. The last result stays until you scan again,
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
- **Switch to MusicBrainz**, under **Update metadata** for an album from
  Discogs, looks for the same release there and previews it in the same way.
  It uses the link that MusicBrainz has to Discogs, or else searches. Check
  the edition after a search.
- **Where it came from**, in an album's details, shows the download folder,
  when its files were written, when and how it was imported, and its album
  tags before and after. An open import has the same under **Source
  details**. Anything that was not recorded at the time shows as unknown.
- **Delete album**, at the end of an album's details, removes it from the
  library and its files from disk, after you confirm. The original download
  is not touched. Other files that Beets does not track, such as logs, stay
  and are listed with the result, unless your Beets setting `clutter` names
  them. Those go with the folder, and the confirmation lists them. **Activity** keeps a list of deletions.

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
