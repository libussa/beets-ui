import { type ReactNode, useEffect, useState } from 'react'
import { ChevronRight } from 'lucide-react'
import { Import, request } from './Accept'
import { Clutter } from './Delete'
import { type AlbumDetails, type Candidate, chosen, duration, type Job, megabytes, timestamp, title } from './data'

type Tracks = AlbumDetails['items']
type Download = { items: Tracks; size: number; unread: string[] }
type Existing = 'keep' | { album: number; revision: string }

/** Undefined while loading, null when it no longer exists, or why it cannot be read. */
function useRead<T>(url: string, changed: string) {
  const [answer, setAnswer] = useState<T | null | Error>()
  useEffect(() => {
    const call = new AbortController()
    fetch(url, { signal: call.signal })
      .then(async (response) => {
        if (response.status === 404) return null
        if (!response.ok) throw Error()
        return response.json()
      })
      .then(setAnswer)
      .catch(() => {
        if (!call.signal.aborted) setAnswer(Error('Cannot be read right now. Open this album again to retry.'))
      })
    return () => call.abort()
  }, [url, changed])
  return answer
}

function each(items: Tracks, value: (track: Tracks[number]) => string | number | null | undefined) {
  return [...new Set(items.map(value).filter(Boolean))].join(', ')
}
function bitrate(items: Tracks) {
  const known = items.filter((track) => track.bitrate)
  const total = known.reduce((sum, track) => sum + track.bitrate!, 0)
  return known.length ? Math.round(total / known.length / 1000) + ' kbps' : ''
}
function quality({ items, size }: Omit<Download, 'unread'>) {
  return {
    Format: each(items, (t) => t.format),
    'Bit depth': each(items, (t) => t.bitdepth && t.bitdepth + ' bit'),
    'Sample rate': each(items, (t) => t.samplerate && t.samplerate / 1000 + ' kHz'),
    Bitrate: bitrate(items),
    Size: megabytes(size),
    Tracks: String(items.length),
    Duration: duration(items.reduce((sum, t) => sum + (t.length || 0), 0)),
  }
}

type Side = Partial<Record<'year' | 'country' | 'label' | 'catalog' | 'media' | 'edition', string | number | null>> & {
  name: string
  files: Omit<Download, 'unread'>
  added: string
}
function side(album: AlbumDetails): Side {
  return { ...album, name: 'Album #' + album.id, files: album, added: timestamp(album.added) }
}

function Facts({ left, right }: { left: Side; right: Side }) {
  const [mine, theirs] = [quality(left.files), quality(right.files)]
  const rows: [string, unknown, unknown][] = [
    ...Object.keys(mine).map((name): [string, unknown, unknown] => [
      name,
      mine[name as keyof typeof mine],
      theirs[name as keyof typeof mine],
    ]),
    ['Year', left.year, right.year],
    ['Media', left.media, right.media],
    ['Edition', left.edition, right.edition],
    ['Label', left.label, right.label],
    ['Catalog no.', left.catalog, right.catalog],
    ['Country', left.country, right.country],
    ['Added', left.added, right.added],
  ]
  return (
    <table>
      <caption>
        {left.name} and {right.name}
      </caption>
      <thead>
        <tr>
          <td />
          <th scope="col">{left.name}</th>
          <th scope="col">{right.name}</th>
        </tr>
      </thead>
      <tbody>
        {rows
          .filter(([, a, b]) => a || b)
          .map(([name, a, b]) => (
            <tr key={name} className={a && b && a !== b && name !== 'Added' ? 'differs' : undefined}>
              <th scope="row">{name}</th>
              <td>{String(a || '–')}</td>
              <td>{String(b || '–')}</td>
            </tr>
          ))}
      </tbody>
    </table>
  )
}

/** Pairs tracks by number, or by order when the numbers are missing or repeated. */
function pair(download: Tracks, album: Tracks) {
  const number = (t: Tracks[number]) => (t.disc || 1) + '-' + t.track
  const numbered = [download, album].every(
    (items) => items.every((t) => t.track) && new Set(items.map(number)).size === items.length,
  )
  const key = (t: Tracks[number], index: number) => (numbered ? number(t) : String(index + 1))
  const rows = new Map<string, { mine?: Tracks[number]; theirs?: Tracks[number] }>()
  download.forEach((track, i) => rows.set(key(track, i), { mine: track }))
  album.forEach((track, i) => rows.set(key(track, i), { ...rows.get(key(track, i)), theirs: track }))
  const discs = [...download, ...album].some((t) => (t.disc || 1) > 1)
  return [...rows]
    .map(([name, tracks]) => ({ name: numbered && !discs ? name.slice(2) : name, ...tracks }))
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))
}

/** The names complete “only in” and “in”. */
function TrackLists({ left, right, names }: { left: Tracks; right: Tracks; names: [string, string] }) {
  const rows = pair(left, right).map((row) => {
    const { mine, theirs } = row
    const notes = !mine
      ? ['Only in ' + names[1]]
      : !theirs
        ? ['Only in ' + names[0]]
        : [
            (mine.title || '').toLowerCase() !== (theirs.title || '').toLowerCase() &&
              `“${theirs.title || theirs.file}” in ${names[1]}`,
            Math.abs((mine.length || 0) - (theirs.length || 0)) > 2 && 'Different duration',
          ].filter((note) => note !== false)
    return { ...row, notes }
  })
  const changed = rows.filter((row) => row.notes.length).length
  return (
    <details className="tracks">
      <summary>
        <ChevronRight size={14} />
        Tracks <small>{changed ? `${changed} of ${rows.length} differ` : 'Same titles and durations'}</small>
      </summary>
      <ol>
        {rows.map(({ name, mine, theirs, notes }) => (
          <li key={name} className={notes.length ? 'differs' : undefined}>
            <span>{name}</span>
            <div>
              <strong>{(mine || theirs)!.title || (mine || theirs)!.file}</strong>
              {notes.map((note) => (
                <small key={note}>{note}</small>
              ))}
            </div>
            <span>
              {[...new Set([mine, theirs].filter((t) => !!t).map((t) => duration(t.length)))].join(' → ')}
            </span>
          </li>
        ))}
      </ol>
    </details>
  )
}

function Against({
  job,
  id,
  match,
  download,
  accepted,
}: {
  job: Job
  id: number
  match: Candidate | null
  download?: Download | null | Error
  accepted: ((attempt: string) => void) | null
}) {
  const album = useRead<AlbumDetails>('/api/library/' + id, job.id)
  if (album === undefined || download === undefined) return <p role="status">Reading both albums…</p>
  if (album === null) return <p>Album #{id} is no longer in the library.</p>
  const problem = [album, download].find((answer) => answer instanceof Error)
  if (album instanceof Error || download instanceof Error) return <p className="problem">{problem!.message}</p>
  if (!download?.items.length) return <p className="problem">The download has no audio files any more.</p>
  // What the download says about itself, before any release is chosen.
  const told = { ...job.tags, ...Object.fromEntries(Object.entries(job.origin_tags || {}).filter(([, value]) => value)) }
  const fewer = album.items.length - (match ? match.mapping.length : download.items.length)
  return (
    <>
      <p>
        <a className="release" href={'#library/' + id}>
          Album #{id}, {title(album)}
        </a>
        {album.release_id && album.release_id === match?.release_id && ' is the same release.'}
      </p>
      <Facts left={{ ...told, name: 'Download', files: download, added: 'New' }} right={side(album)} />
      <TrackLists left={download.items} right={album.items} names={['the download', 'the library']} />
      {download.unread.length > 0 && (
        <p className="problem">Unreadable, so left out of an import: {download.unread.join(', ')}</p>
      )}
      {accepted && (
        <Answer
          label={'Replace album #' + id}
          job={job}
          match={match}
          existing={{ album: id, revision: album.revision }}
          accepted={accepted}
          danger
        >
          , then delete{' '}
          <strong>
            {title(album)} by {album.artist || 'Unknown artist'}
          </strong>{' '}
          (album #{id}, {album.items.length} tracks, {megabytes(album.size)}) from the library and from disk? It is
          deleted only after the new files are checked, and that cannot be undone.
          <Clutter album={album} />
          {fewer > 0 && ` The new album has ${fewer} fewer ${fewer === 1 ? 'track' : 'tracks'}.`}
        </Answer>
      )}
    </>
  )
}

function Answer({
  label,
  job,
  match,
  existing,
  accepted,
  danger,
  children,
}: {
  label: string
  job: Job
  match: Candidate | null
  existing: Existing
  accepted: (attempt: string) => void
  danger?: boolean
  children: ReactNode
}) {
  const count = match ? match.mapping.length : job.tracks
  return (
    <Import
      label={label}
      confirm={danger ? 'Import and replace' : 'Import'}
      danger={danger}
      send={() => request(job, match ? 'accept' : 'as-is', { release: match?.release_id, provider: match?.provider, existing })}
      accepted={accepted}
    >
      Import {count} {count === 1 ? 'file' : 'files'} as{' '}
      <strong>{match ? match.title : job.as_is!.title}</strong>
      {match ? '' : ' with their current tags'}
      {children}
      {match && match.extra!.length > 0 && ` Files left out of the library: ${match.extra!.length}.`}
    </Import>
  )
}

/** The download beside each album Beets takes for the same one. */
export function Duplicates({ job, accepted }: { job: Job; accepted: ((attempt: string) => void) | null }) {
  const download = useRead<Download>(`/api/jobs/${job.id}/files`, job.id)
  const releases = job.candidates.filter((match) => match.release_id && match.missing && match.extra)
  const asIs = !!job.as_is?.title
  const [picked, setPicked] = useState(job.decision === 'as-is' ? -1 : releases.findIndex((match) => chosen(job, match)))
  const match = releases[picked] || null
  const importing = job.comparable && (match || asIs) ? accepted : null
  return (
    <section className="matches duplicates match-data">
      <h3>Compare</h3>
      <p className="note">
        A higher sample rate or bit depth does not mean a better master. Listen before you replace one.
      </p>
      {importing && releases.length + Number(asIs) > 1 && (
        <label>
          Import as{' '}
          <select value={picked} onChange={(event) => setPicked(Number(event.target.value))}>
            {releases.map((match, index) => (
              <option key={index} value={index}>
                {[match.title, match.year, match.country, match.label, match.edition, match.provider].filter(Boolean).join(' · ')}
              </option>
            ))}
            {asIs && <option value={-1}>Current tags, no release</option>}
          </select>
        </label>
      )}
      {job.duplicates.map((id) => (
        <Against key={id} id={id} job={job} match={match} download={download} accepted={importing} />
      ))}
      {importing && (
        <Answer label="Keep both" job={job} match={match} existing="keep" accepted={importing}>
          {' '}
          and keep what is in the library? If your path settings put both in one folder, nothing is imported.
        </Answer>
      )}
      {accepted && job.current && !job.set_aside && !job.comparable && (
        <p className="note">Match again to choose what to do with this download.</p>
      )}
    </section>
  )
}

/** Two albums that are both in the library. */
export function Pair({ ids, changed }: { ids: [number, number]; changed: string }) {
  const left = useRead<AlbumDetails>('/api/library/' + ids[0], changed)
  const right = useRead<AlbumDetails>('/api/library/' + ids[1], changed)
  if (left === undefined || right === undefined) return <p role="status">Reading both albums…</p>
  if (left instanceof Error || right instanceof Error) return <p className="problem">These albums cannot be read right now.</p>
  const lost = !left ? ids[0] : !right ? ids[1] : 0
  if (!left || !right) return <p>Album #{lost} is no longer in the library.</p>
  return (
    <div className="duplicates match-data">
      {left.release_id && right.release_id && (
        <p>{left.release_id === right.release_id ? 'Both are the same release.' : 'These are different releases.'}</p>
      )}
      <Facts left={side(left)} right={side(right)} />
      <TrackLists left={left.items} right={right.items} names={['#' + left.id, '#' + right.id]} />
      {[left, right].map((album) => (
        <p key={album.id}>
          <a className="release" href={'#library/check/' + album.id}>
            Open #{album.id}, {title(album)}
          </a>{' '}
          {album.folders.join(', ')}
        </p>
      ))}
    </div>
  )
}
