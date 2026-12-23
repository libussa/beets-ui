import { useState } from 'react'
import { ArrowLeftRight, ChevronRight, RefreshCw, Tags } from 'lucide-react'
import { type AlbumDetails, refusal, timestamp, usePoll } from './data'
import { Release } from './Details'

type Change = {
  field: string
  library: string | null
  value: string | null
  file: string | null
  written: boolean
  tracks: number[]
}
type Told = {
  id: string
  status: string
  at: string
  reason?: string
  tracks?: { disc: number | null; track: number | null; title: string | null }[]
  unmatched?: number[]
  changes?: Change[]
  left?: string[]
  switch?: { release_id: string; distance: number; linked: boolean }
} | null

const refused: Record<string, string> = {
  unknown_album: 'This album is no longer in the library.',
  no_release: 'This album was imported without a release, so there is nothing to compare it with.',
  files_missing: 'Some files of this album are gone. Repair it first.',
  linked_files: 'A file of this album is linked from another place, such as a download. Writing tags would change it there too.',
  outside_library: 'This album has files outside the music folder.',
  not_writable: 'Beets may not write to the files of this album.',
  unreadable_file: 'Beets cannot read a file of this album.',
  no_provider: 'The provider of this release is not enabled in Beets.',
  provider_failure: 'The provider did not answer. Try again later.',
  release_missing: 'The provider did not return this release. It may have been removed.',
  not_discogs: 'This album no longer has a release from Discogs.',
  not_on_musicbrainz: 'No release on MusicBrainz matches this album well enough. It may not be there yet.',
  tracks_differ: 'The release on MusicBrainz has other tracks than this album, so it is not the same one.',
  no_track_matches: 'No track of this album could be matched with the release.',
  album_changed: 'The album changed since this preview. Nothing was written. Look again.',
  preview_gone: 'This preview is no longer valid. Look again.',
  write_failed: 'A file could not be written, so Beets stopped there. Look again to see what is left.',
}
const names: Record<string, string> = {
  album: 'Album',
  albumartist: 'Album artist',
  albumartists: 'Album artists',
  albumdisambig: 'Edition',
  albumstatus: 'Status',
  albumtype: 'Type',
  albumtypes: 'Types',
  catalognum: 'Catalog number',
  comp: 'Compilation',
  data_source: 'Provider',
  disctitle: 'Disc title',
  disctotal: 'Discs',
  isrc: 'ISRC',
  mb_albumid: 'Release',
  mb_workid: 'Work ID',
  track: 'Track number',
  track_alt: 'Track on the sleeve',
  tracktotal: 'Tracks',
}
const label = (field: string) => names[field] || (field[0].toUpperCase() + field.slice(1)).replaceAll('_', ' ')
// For programs rather than people. A new release is worth seeing.
const technical = (field: string) =>
  field !== 'mb_albumid' && (/^(mb|discogs|acoustid|rg|r128)_/.test(field) || /_(ids?|sort|credit)$/.test(field))
const busy = (told?: Told) => !!told && ['looking', 'queued', 'running'].includes(told.status)

function where(change: Change, told: NonNullable<Told>) {
  const tracks = told.tracks || []
  if (!change.tracks.length) return 'Album'
  if (change.tracks.length === tracks.length) return tracks.length > 1 ? 'All tracks' : 'The only track'
  if (change.tracks.length > 1) return `${change.tracks.length} of ${tracks.length} tracks`
  const { disc, track, title } = tracks[change.tracks[0]]
  const discs = new Set(tracks.map((one) => one.disc)).size > 1
  return [discs && disc && `Disc ${disc}`, track, title].filter(Boolean).join(' · ')
}
function Now({ change }: { change: Change }) {
  const same = change.library === change.value
  const note = same ? 'Only in the file' : change.written && change.file !== change.library && `In the file: ${change.file ?? 'empty'}`
  return (
    <>
      {(same ? change.file : change.library) ?? 'Empty'}
      {note && <small>{note}</small>}
    </>
  )
}

function Changes({ told, changes }: { told: NonNullable<Told>; changes: Change[] }) {
  const fields = [...new Set(changes.map((change) => change.field))]
  return (
    <table>
      <caption>Changes</caption>
      <thead>
        <tr>
          <td />
          <th scope="col">Now</th>
          <th scope="col">New</th>
        </tr>
      </thead>
      <tbody>
        {fields.map((field) => {
          const [first, ...more] = changes.filter((change) => change.field === field)
          return more.length ? (
            <tr key={field}>
              <th scope="row">{label(field)}</th>
              <td colSpan={2}>
                <details>
                  <summary>
                    <ChevronRight size={13} /> {more.length + 1} different changes
                  </summary>
                  <ul>
                    {[first, ...more].map((change, i) => (
                      <li key={i}>
                        <small>{where(change, told)}</small>
                        <Now change={change} /> → {change.value ?? 'Empty'}
                      </li>
                    ))}
                  </ul>
                </details>
              </td>
            </tr>
          ) : (
            <tr key={field}>
              <th scope="row">
                {label(field)}
                <small>{where(first, told)}</small>
              </th>
              <td>
                <Now change={first} />
              </td>
              <td>{first.value ?? 'Empty'}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

function Preview({ told, apply }: { told: NonNullable<Told>; apply: () => void }) {
  const { changes = [], unmatched = [], tracks = [] } = told
  const main = changes.filter((change) => !technical(change.field))
  const rest = changes.filter((change) => technical(change.field))
  const files = new Set(changes.filter((change) => change.written).flatMap((change) => change.tracks)).size
  return (
    <>
      {told.switch && (
        <p>
          {told.switch.linked
            ? 'MusicBrainz says that it is the same release as the one on Discogs. '
            : `Found by a search, and ${(100 * (1 - told.switch.distance)).toFixed(1)}% alike. Check that it is the same edition. `}
          <Release id={told.switch.release_id} />
        </p>
      )}
      {main.length > 0 ? <Changes told={told} changes={main} /> : <p>Only identifiers, sort names and the like change.</p>}
      {rest.length > 0 && (
        <details>
          <summary>
            <ChevronRight size={13} /> Identifiers, sort names and the like ({new Set(rest.map((c) => c.field)).size})
          </summary>
          <Changes told={told} changes={rest} />
        </details>
      )}
      {unmatched.length > 0 && (
        <p>
          Not in the release, so these keep the metadata they have in the library:{' '}
          {unmatched.map((n) => tracks[n]?.title || 'Untitled').join(', ')}.
        </p>
      )}
      <p>
        {files ? `Beets rewrites the tags of ${files} ${files === 1 ? 'file' : 'files'}.` : 'Only the library changes, no file.'}{' '}
        File and folder names stay. This cannot be undone here.
      </p>
      <button className="action primary" onClick={apply}>
        <Tags size={14} /> Write these changes
      </button>
    </>
  )
}

/** Compare an album with its release as it is now, then write what the user saw. */
export function Refresh({ album, written }: { album: AlbumDetails; written: () => void }) {
  const [told, setTold] = useState<Told>()
  const [asked, setAsked] = useState(0)
  const [wrote, setWrote] = useState(false)
  const [error, setError] = useState('')
  const url = `/api/library/${album.id}/refresh`
  usePoll(
    async (signal) => {
      const response = await fetch(url, { signal, cache: 'no-store' })
      if (response.status === 404) return // Such as from an older worker
      if (!response.ok) throw Error()
      const { refresh } = await response.json()
      setTold(refresh)
      if (busy(refresh)) return 1000
      if (wrote) {
        setWrote(false)
        written()
      }
    },
    5000,
    [url, asked],
  )
  async function ask(path: string, body?: object) {
    setError('')
    const problem = await refusal(url + path, refused, body)
    if (problem) return setError(problem)
    setWrote(path === '/apply')
    setAsked(asked + 1)
  }
  if (told === undefined || !album.release_id) return null
  return (
    <details className="more">
      <summary>
        <RefreshCw size={17} />
        Update metadata
        <ChevronRight size={16} />
      </summary>
      <div className="facts refresh">
        <p>
          Looks up the release again and compares it with the library and the tags in the files. You see every change
          before anything is written.
        </p>
        {told?.status === 'looking' && <p role="status">Looking up the release…</p>}
        {(told?.status === 'queued' || told?.status === 'running') && (
          <p role="status">Beets writes the changes, once no import is running…</p>
        )}
        {told?.status === 'same' && <p>Nothing to change. Looked on {timestamp(told.at)}.</p>}
        {told?.status === 'failed' && (
          <p className="problem">{refused[told.reason || ''] || 'That did not work. The Beets log may say why.'}</p>
        )}
        {told?.status === 'done' && (
          <p>
            {told.left?.length
              ? `Written, but these fields still differ, as Beets or the file format does not keep them: ${told.left.map(label).join(', ')}.`
              : 'The library and the files are up to date.'}
          </p>
        )}
        {told?.status === 'ready' && <Preview told={told} apply={() => ask('/apply', { preview: told.id })} />}
        {!busy(told) && (
          <button className="action" onClick={() => ask('')}>
            <RefreshCw size={14} /> {told?.status === 'ready' && !told.switch ? 'Look again' : 'Look for changes'}
          </button>
        )}
        {!busy(told) && !told?.switch && album.provider === 'Discogs' && (
          <>
            <p>
              This album has its metadata from Discogs. Beets can look for the same release on MusicBrainz, which often
              has more. You see those changes first too.
            </p>
            <button className="action" onClick={() => ask('', { switch: true })}>
              <ArrowLeftRight size={14} /> Switch to MusicBrainz
            </button>
          </>
        )}
        {error && <p className="problem">{error}</p>}
      </div>
    </details>
  )
}
