import { ChevronRight, ExternalLink } from 'lucide-react'
import { type Candidate, duration, type Job, type Tags, type Track } from './data'

export const fields: [keyof Tags, string, string][] = [
  ['artist', 'Artist', 'artist'],
  ['title', 'Album', 'album'],
  ['year', 'Year', 'year'],
  ['country', 'Country', 'country'],
  ['label', 'Label', 'label'],
  ['catalog', 'Catalog no.', 'catalognum'],
  ['media', 'Media', 'media'],
  ['edition', 'Edition', 'albumdisambig'],
]
const penaltyNames: Record<string, string> = {
  tracks: 'track details',
  catalognum: 'catalog number',
  albumdisambig: 'edition',
  mediums: 'disc count',
  album_id: 'release ID',
  data_source: 'provider',
  track_title: 'title',
  track_length: 'duration',
  track_index: 'position',
  track_artist: 'artist',
  track_id: 'recording ID',
  medium: 'disc',
}
export function penaltyName(name: string) {
  return penaltyNames[name] || name.replaceAll('_', ' ')
}

// Penalties follow the tags Beets matched with and its configured preferences,
// so a cost can sit beside equal values and differing values can cost nothing.
function points(weight: number | null) {
  return weight === null ? 'penalized' : '−' + (100 * weight).toFixed(1)
}

// Values that cannot be equal by accident once case, accents and marks are gone.
function plain(value: string | number) {
  return String(value).normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
}
const always = ['artist', 'title', 'year', 'country', 'catalog']

/** How a release differs from the files, most costly first. A value that either
 * the tags or the origin file agree with is not a difference. */
export function differences(job: Job, match: Candidate) {
  const cost = new Map(match.penalties.map((p) => [p.name, p.weight ?? 0]))
  const found: [number, string][] = []
  for (const [key, name, penalty] of fields) {
    const known = [job.origin_tags?.[key], job.tags?.[key]].filter((value) => !!value)
    const offered = match[key]
    if (!known.length || !offered || !(always.includes(key) || cost.has(penalty))) continue
    if (known.every((value) => plain(value!) !== plain(offered)))
      found.push([cost.get(penalty) ?? 0, `${name} ${known[0]} → ${offered}`])
  }
  if (match.missing?.length) found.push([cost.get('missing_tracks') ?? 0, match.missing.length + ' missing'])
  if (match.extra?.length) found.push([cost.get('unmatched_tracks') ?? 0, match.extra.length + ' extra'])
  const tracks = match.mapping.filter((track) => track.penalties.length)
  if (tracks.length) {
    const gaps = tracks.map((t) => (t.length && t.target_length ? Math.abs(t.length - t.target_length) : 0))
    const gap = duration(Math.max(...gaps))
    const kinds = [...new Set(tracks.flatMap((track) => track.penalties))].map((kind) =>
      kind === 'track_length' && gap ? `duration (up to ${gap})` : penaltyName(kind),
    )
    const count = tracks.length === 1 ? '1 track differs' : tracks.length + ' tracks differ'
    found.push([cost.get('tracks') ?? 0, `${count} in ${kinds.join(', ')}`])
  }
  return found.sort((a, b) => b[0] - a[0]).map(([, text]) => text)
}

function Evidence({ job, match }: { job: Job; match: Candidate }) {
  return (
    <details className="tracks">
      <summary>
        <ChevronRight size={14} />
        Beets evidence
      </summary>
      <pre tabIndex={0}>{JSON.stringify({ recommendation: job.recommendation, ...match }, null, 2)}</pre>
    </details>
  )
}

function Fields({ job, match }: { job: Job; match: Candidate }) {
  if (!job.tags) return null
  const penalized = new Map(match.penalties.map((p) => [p.name, p.weight]))
  const origin = job.origin_tags
  const rows = fields.filter(([key]) => job.tags![key] || origin?.[key] || match[key])
  return (
    <table>
      <caption>Album comparison</caption>
      <thead>
        <tr>
          <td />
          <th scope="col">Files</th>
          {origin && <th scope="col">Origin</th>}
          <th scope="col">Release</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([key, name, penalty]) => (
          <tr key={key} className={penalized.has(penalty) ? 'differs' : undefined}>
            <th scope="row">{name}</th>
            <td>{job.tags![key] ?? '–'}</td>
            {origin && <td>{origin[key] ?? '–'}</td>}
            <td>
              {match[key] ?? '–'}
              {penalized.has(penalty) && <small> {points(penalized.get(penalty)!)}</small>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function TrackRow({ track, note, position }: { track: Track; note?: string; position?: string }) {
  const paired = !note
  const name = track.target ?? track.title ?? track.file ?? 'Untitled'
  const lengths = [track.length, track.target_length].filter((n) => n !== null).map(duration)
  return (
    <li className={note || track.penalties.length ? 'differs' : undefined}>
      <span>{position ?? '–'}</span>
      <div>
        <strong>{name}</strong>
        {paired && track.title !== track.target && <small>Tagged {track.title || 'untitled'}</small>}
        {(note || track.penalties.length > 0) && (
          <small>{note || 'Differs in ' + track.penalties.map(penaltyName).join(', ')}</small>
        )}
      </div>
      <span>{[...new Set(lengths)].join(' → ')}</span>
    </li>
  )
}

function Tracks({ match }: { match: Candidate }) {
  const release = [
    ...match.mapping.map((track) => ({ track, note: undefined })),
    ...(match.missing || []).map((track) => ({ track, note: 'Missing from the files' })),
  ].sort((a, b) => (a.track.index ?? 0) - (b.track.index ?? 0))
  const extra = match.extra || []
  if (!release.length && !extra.length) return null
  const counts = [
    match.mapping.length + ' matched',
    match.missing?.length && match.missing.length + ' missing',
    extra.length && extra.length + ' extra',
  ]
  const discs = new Set(release.map(({ track }) => track.medium)).size > 1
  return (
    <details className="tracks">
      <summary>
        <ChevronRight size={14} />
        Tracks <small>{counts.filter(Boolean).join(' · ')}</small>
      </summary>
      <ol>
        {release.map(({ track, note }, i) => (
          <TrackRow
            key={i}
            track={track}
            note={note}
            position={
              discs && track.medium && track.medium_index
                ? track.medium + '-' + track.medium_index
                : track.index?.toString()
            }
          />
        ))}
        {extra.map((track, i) => (
          <TrackRow key={'extra' + i} track={track} note="Not on this release" />
        ))}
      </ol>
    </details>
  )
}

export function Comparison({ job, match }: { job: Job; match: Candidate }) {
  return (
    <>
      {match.penalties.length > 0 && (
        <p>
          Score —{' '}
          {match.penalties
            .map((p) => penaltyName(p.name) + (p.weight === null ? '' : ' ' + points(p.weight)))
            .join(', ')}
        </p>
      )}
      <Fields job={job} match={match} />
      <Tracks match={match} />
      <Evidence job={job} match={match} />
    </>
  )
}

function quote(value: string) {
  return '"' + value.replace(/["\\]/g, '\\$&') + '"'
}
function searchUrl(query: string) {
  return 'https://musicbrainz.org/search?' + new URLSearchParams({ query, type: 'release', method: 'advanced' })
}

export function SearchLinks({ job }: { job: Job }) {
  const artist = job.origin_tags?.artist || job.tags?.artist || job.artist
  const album = job.origin_tags?.title || job.tags?.title || job.title
  const catalog = job.origin_tags?.catalog || job.tags?.catalog
  const links = [
    album && {
      name: 'artist and album',
      query: (artist ? `artist:${quote(artist)} AND ` : '') + `release:${quote(album)}`,
    },
    catalog && { name: 'catalog number', query: `catno:${quote(catalog)}` },
  ].filter((link) => !!link)
  if (!links.length) return null
  return (
    <p className="searches">
      Search MusicBrainz by
      {links.map((link) => (
        <a className="release" key={link.name} href={searchUrl(link.query)} target="_blank" rel="noreferrer">
          {link.name} <ExternalLink size={13} />
        </a>
      ))}
    </p>
  )
}
