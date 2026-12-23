import { type ReactNode, useState } from 'react'
import { ArrowLeft, ChevronRight, CircleCheck, Folder, RefreshCw } from 'lucide-react'
import { type Album, megabytes, post, relative, timestamp, title, usePoll } from './data'
import { Art } from './Details'
import { Pair } from './Duplicate'

const SHOWN = 100
type Finding = Album & {
  missing: { count: number; notes: string[] } | null
  gone: string[]
  art: 'none' | 'gone' | null
}
type Stray = { folder: string; audio: number; files: number; size: number; names: string[] }
type Group = { reason: 'release' | 'name' | 'edition'; albums: (Album & { edition: string | null })[] }
type Result = {
  at: string
  seconds: number
  albums: number
  tracks: number
  findings: Finding[]
  duplicates?: Group[] // Absent from older results
  switchable?: Album[] | null // Null when MusicBrainz did not answer
  loose: string[]
  unknown: number
  folders: Stray[]
  more: number
  beside: number
  unreadable: number
}
type Answer = { running: boolean; error: string | null; result: Result | null }

const errors: Record<string, string> = {
  music_unavailable: 'The music folder is not there, or none of the library’s files are. Check the disk, then scan again.',
  scan_failed: 'The last scan stopped on an error. The Beets log has the details.',
}

function count(number: number, one: string, many = one + 's') {
  return number.toLocaleString() + ' ' + (number === 1 ? one : many)
}

function Section<T>({
  name,
  note,
  found,
  total = found.length,
  row,
}: {
  name: string
  note: ReactNode
  found: T[]
  total?: number
  row: (item: T) => ReactNode
}) {
  const [shown, setShown] = useState(SHOWN)
  return (
    <details className="more panel check">
      <summary>
        {name}
        {total ? <span className="total">{total.toLocaleString()}</span> : <CircleCheck size={16} aria-label="None" />}
        <ChevronRight size={16} />
      </summary>
      <p className="note">{note}</p>
      <div className="albums">{found.slice(0, shown).map(row)}</div>
      {found.length > shown && (
        <button className="action more-albums" onClick={() => setShown(shown + SHOWN)}>
          Show more
        </button>
      )}
      {total > found.length && shown >= found.length && (
        <p className="note">Only the first {found.length.toLocaleString()} are listed.</p>
      )}
    </details>
  )
}

function row<T extends Album>(what: (album: T) => string) {
  return (album: T) => (
    <button key={album.id} onClick={() => (location.hash = 'library/check/' + album.id)}>
      <Art item={album} />
      <span className="identity">
        <strong>{title(album)}</strong>
        <span>{[album.artist || 'Unknown artist', album.year].filter(Boolean).join(' · ')}</span>
        <span className="finding-note">{what(album)}</span>
      </span>
    </button>
  )
}

function stray({ folder, audio, files, size, names }: Stray) {
  const kinds = [audio && count(audio, 'audio file'), files > audio && count(files - audio, 'other file')]
  return (
    <div className="stray" key={folder}>
      <Folder size={16} />
      <span>
        <strong>{folder === '.' ? 'Top of the music folder' : folder}</strong>
        <small>{[...kinds, megabytes(size)].filter(Boolean).join(' · ')}</small>
        <small>
          {names.join(', ')}
          {files > names.length && ' and ' + (files - names.length) + ' more'}
        </small>
      </span>
    </div>
  )
}

const reasons = {
  release: 'The same release',
  name: 'The same artist and title',
  edition: 'Other editions of one album',
}

function Same({ group, changed }: { group: Group; changed: string }) {
  const [open, setOpen] = useState(false)
  const [first, ...others] = group.albums
  return (
    <details className="same" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <Art item={first} />
        <span className="identity">
          <strong>{title(first)}</strong>
          <span>{first.artist || 'Unknown artist'}</span>
          <span className="finding-note">{reasons[group.reason]}</span>
          {group.albums.map((album) => (
            <small key={album.id}>
              {[`#${album.id}`, album !== first && title(album), album.year, album.format, count(album.tracks || 0, 'track'), album.edition]
                .filter(Boolean)
                .join(' · ')}
            </small>
          ))}
        </span>
        <ChevronRight size={16} />
      </summary>
      {open && others.map((album) => <Pair key={album.id} ids={[first.id, album.id]} changed={changed} />)}
    </details>
  )
}

function Findings({ result, changed }: { result: Result; changed: string }) {
  const having = (test: (album: Finding) => unknown) => result.findings.filter(test)
  const loose = result.loose.length
  return (
    <>
      <Section
        name="Missing files"
        note={
          <>
            Tracks in the library whose file is gone from the disk.
            {loose > 0 && ` Also ${count(loose, 'track')} without an album: ${result.loose.slice(0, 20).join(', ')}${loose > 20 ? '…' : ''}`}
          </>
        }
        found={having((a) => a.gone.length)}
        total={having((a) => a.gone.length).length + loose}
        row={row((a) => count(a.gone.length, 'file') + ' gone: ' + a.gone.slice(0, 3).join(', ') + (a.gone.length > 3 ? '…' : ''))}
      />
      <Section
        name="Incomplete albums"
        note={
          'Albums with fewer tracks than their tags say. Some are kept that way on purpose, and an absent disc can be a DVD.' +
          (result.unknown ? ` ${count(result.unknown, 'album')} could not be checked, as the tags give no total.` : '')
        }
        found={having((a) => a.missing)}
        row={row((a) => 'Missing ' + a.missing!.notes.join('; '))}
      />
      {result.duplicates && (
        <Section
          name="Duplicate albums"
          note="Albums that are in the library more than once. Other editions are often kept on purpose. Open one to compare them. To delete an album, open it from the comparison."
          found={result.duplicates}
          row={(group) => <Same key={group.reason + group.albums[0].id} group={group} changed={changed} />}
        />
      )}
      {result.switchable && (
        <Section
          name="Discogs albums also on MusicBrainz"
          note="Albums with metadata from Discogs whose release MusicBrainz links to. Open one and choose “Update metadata” to switch it. Others may be there without a link."
          found={result.switchable}
          row={row(() => 'Can be switched to MusicBrainz')}
        />
      )}
      {result.switchable === null && (
        <p className="note">MusicBrainz did not answer, so albums from Discogs were not looked up there.</p>
      )}
      <Section
        name="Missing covers"
        note="Albums without a cover file in the library. Covers inside the audio files are not looked at."
        found={having((a) => a.art)}
        row={row((a) => (a.art === 'gone' ? 'The cover file is gone' : 'No cover'))}
      />
      <Section
        name="Files outside the library"
        note={
          'Audio the library does not use, and folders without an album. Hidden files are left out, and so is anything too recent to be sure of.' +
          (result.beside ? ` ${count(result.beside, 'other file')} beside albums, such as logs and scans, are not listed.` : '')
        }
        found={result.folders}
        total={result.folders.length + result.more}
        row={stray}
      />
    </>
  )
}

/** What a scan of the library found. Scanning only reads. */
export function Check({ changed }: { changed: string }) {
  const [answer, setAnswer] = useState<Answer>()
  const [problem, setProblem] = useState('')
  const [asked, setAsked] = useState(0)
  const running = !!answer?.running
  usePoll(
    async (signal) => {
      const response = await fetch('/api/scan', { signal, cache: 'no-store' })
      if (!response.ok) throw Error()
      const next: Answer = await response.json()
      setAnswer(next)
      setProblem('')
      if (next.running) return 1500
    },
    10000,
    [asked],
    () => setProblem('The importer cannot be reached right now. Trying again…'),
  )
  async function start() {
    try {
      const response = await post('/api/scan')
      if (!response.ok) throw Error()
      setAsked(asked + 1)
    } catch {
      setProblem('The scan could not be started. Is the importer running?')
    }
  }
  const result = answer?.result
  return (
    <>
      <div className="toolbar">
        <h1>Library check</h1>
        <a className="action" href="#library">
          <ArrowLeft size={14} /> Library
        </a>
        <button className="action primary" disabled={running || !answer} onClick={start}>
          <RefreshCw size={14} /> {running ? 'Scanning…' : result ? 'Scan again' : 'Scan now'}
        </button>
      </div>
      {problem && <p role="alert">{problem}</p>}
      {answer?.error && !running && <p role="alert">{errors[answer.error] || errors.scan_failed}</p>}
      <p className="scanned" role="status">
        {running && 'Looking through every album and folder. You can leave this page. '}
        {result ? (
          <span title={timestamp(result.at)}>
            {running ? 'Below is the scan from ' : 'Scanned '}
            {relative(result.at).toLowerCase()}: {count(result.albums, 'album')}, {count(result.tracks, 'track')}.
          </span>
        ) : (
          answer && !running && 'Look for missing files, tracks and covers, for duplicates, and for files the library does not use. '
        )}
        {answer && !running && ' A scan changes nothing.'}
      </p>
      {!!result?.unreadable && (
        <p role="alert">{count(result.unreadable, 'folder')} could not be read, so this may be incomplete.</p>
      )}
      {result && <Findings key={result.at} result={result} changed={changed} />}
    </>
  )
}
