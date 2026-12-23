import { useEffect, useState } from 'react'
import { ChevronRight, ImageDown, Search } from 'lucide-react'
import { type AlbumDetails, timestamp } from './data'

type Told = { status: string; at: string; reason?: string; attempt?: string; folder?: string } | null
type Answer = { cover: Told; find: Told }
type Kind = keyof Answer

const refused: Record<string, string> = {
  unknown_album: 'This album is no longer in the library.',
  has_cover: 'This album has a cover by now. Open it again.',
  no_fetchart: 'Beets runs without its fetchart plugin, which gets covers.',
  folder_missing: 'The folder of this album is gone, so there is no place for a cover.',
  shared_folder: 'Another album uses the same folder, so a cover could overwrite its own.',
  file_in_the_way: 'The folder already has a cover file that Beets does not accept. Move it away first.',
  not_settled: 'The download is being imported or matched right now. Try again after that.',
}
const running = (told: Told) => told?.status === 'queued' || told?.status === 'running'

function Outcome({ kind, told }: { kind: Kind; told: NonNullable<Told> }) {
  if (running(told))
    return (
      <p role="status">
        {kind === 'cover' ? 'Beets is looking for a cover, once no import is running…' : 'Looking through the downloads…'}
      </p>
    )
  if (told.status === 'failed')
    return <p className="problem">{refused[told.reason || ''] || 'That did not work. The Beets log may say why.'}</p>
  if (kind === 'cover') return <p>{told.status === 'done' ? 'Cover added.' : 'No source has a cover for this album.'}</p>
  if (told.status === 'done')
    return (
      <p>
        Found a download that can help.{' '}
        <a className="origin" href={'#activity/' + told.attempt}>
          Compare it, then replace this album <ChevronRight size={14} />
        </a>
      </p>
    )
  return (
    <p>
      {told.status === 'no_better'
        ? `The download has nothing that is missing here: ${told.folder}`
        : 'No download of this album was found. Get it again, and Beets reports it as a duplicate to compare.'}{' '}
      <small>Looked on {timestamp(told.at)}.</small>
    </p>
  )
}

/** What an album lacks, and the ways to bring it back. */
export function Repair({ album, repaired }: { album: AlbumDetails; repaired: () => void }) {
  const [answer, setAnswer] = useState<Answer>()
  const [asked, setAsked] = useState(0)
  const [error, setError] = useState('')
  const gone = album.items.filter((track) => track.size === null).length
  const bare = album.covered === false
  const broken = bare || gone > 0 || !!album.missing
  const url = `/api/library/${album.id}/repairs`
  useEffect(() => {
    if (!broken) return
    const request = new AbortController()
    let timer: number
    async function refresh() {
      try {
        const response = await fetch(url, { signal: request.signal, cache: 'no-store' })
        if (!response.ok) return
        const next: Answer = await response.json()
        setAnswer(next)
        if (running(next.cover) || running(next.find)) timer = window.setTimeout(refresh, 1000)
        else if (asked && next.cover?.status === 'done') repaired()
      } catch {
        if (!request.signal.aborted) timer = window.setTimeout(refresh, 5000)
      }
    }
    refresh()
    return () => {
      request.abort()
      window.clearTimeout(timer)
    }
  }, [url, asked, broken])
  async function ask(kind: Kind) {
    setError('')
    try {
      const response = await fetch(`${url}/${kind}`, { method: 'POST', headers: { 'X-Beets-UI': '1' } })
      if (!response.ok) {
        const { detail } = await response.json()
        setError(refused[detail] || 'The importer cannot do this right now. Try again later.')
      } else setAsked(asked + 1)
    } catch {
      setError('No answer from the importer. Trying again is safe.')
    }
  }
  if (!broken) return null
  const lacks = [
    gone > 0 && `${gone} of ${album.items.length} files are gone from the disk`,
    album.missing && `the tags say it also had ${album.missing.notes.join('; ')}`,
    bare && 'it has no cover file',
  ].filter((lack) => !!lack)
  const text = lacks.join(', and ')
  return (
    <section className="more repair">
      <p>{text[0].toUpperCase() + text.slice(1)}.</p>
      {(gone > 0 || album.missing) && (
        <button className="action" disabled={!answer || running(answer.find)} onClick={() => ask('find')}>
          <Search size={14} /> Find the download
        </button>
      )}
      {bare && gone < album.items.length && (
        <button className="action" disabled={!answer || running(answer.cover)} onClick={() => ask('cover')}>
          <ImageDown size={14} /> Fetch a cover
        </button>
      )}
      {error && <p className="problem">{error}</p>}
      {(gone > 0 || album.missing) && answer?.find && <Outcome kind="find" told={answer.find} />}
      {bare && answer?.cover && <Outcome kind="cover" told={answer.cover} />}
    </section>
  )
}
