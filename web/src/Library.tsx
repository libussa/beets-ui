import { useEffect, useRef, useState } from 'react'
import { AlertCircle, ChevronRight, FileMusic, Files, Grid2X2, List, ListChecks, Search, X } from 'lucide-react'
import { type Album, type AlbumDetails, duration, type Job, megabytes, relative, type State, timestamp, title } from './data'
import { Delete, Removed } from './Delete'
import { Check } from './Check'
import { Art, Badge, Heading, Release } from './Details'
import { Dialog, Empty } from './Dialog'
import { Repair } from './Repair'
import { Refresh } from './Refresh'
import { Provenance } from './Provenance'

const PAGE = 60
const orders = { added: 'Recently added', artist: 'Artist A–Z', year: 'Newest release' }
type Order = keyof typeof orders
const sizes = { small: 'Small', medium: 'Medium', large: 'Large' }
type Page = { albums: Album[]; total: number; formats: string[] }

class Failed extends Error {
  constructor(public status: number) {
    super()
  }
}
async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal })
  if (!response.ok) throw new Failed(response.status)
  return response.json()
}

export function Library({ data, album, checking }: { data: State; album?: number; checking: boolean }) {
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState<Order>('added')
  const [format, setFormat] = useState('')
  const [count, setCount] = useState(PAGE)
  const [list, setList] = useState(localStorage.getItem('library') === 'list')
  const [size, setSize] = useState(localStorage.getItem('covers') || 'small')
  const [found, setFound] = useState<Page>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const search = useRef<HTMLInputElement>(null)
  const event = [data.health.last_event, data.removals[0]?.at].join()
  const [deleting, setDeleting] = useState<string>()
  const removal = data.removals.find((r) => r.id === deleting)

  useEffect(() => {
    if (!data.actions) return
    const request = new AbortController()
    const { signal } = request
    async function refresh() {
      // One page holds at most 200 albums. Read again all that are shown.
      const pages: Page[] = []
      for (let offset = 0; offset < count; offset += 180) {
        const limit = String(Math.min(180, count - offset))
        const params = new URLSearchParams({ q: query.trim(), format, sort: order, offset: String(offset), limit })
        const page = await read<Page>('/api/library?' + params, signal)
        pages.push(page)
        if (offset + page.albums.length >= page.total) break
      }
      setFound({ ...pages[0], albums: pages.flatMap((page) => page.albums) })
      setFailed(false)
    }
    const timer = window.setTimeout(
      () =>
        refresh().catch(() => {
          if (!signal.aborted) setFailed(true)
        }),
      200,
    )
    return () => {
      window.clearTimeout(timer)
      request.abort()
    }
  }, [data.actions, query, format, order, count, event, attempt])

  useEffect(() => {
    if (!failed) return
    const timer = window.setTimeout(() => setAttempt((n) => n + 1), 10000)
    return () => window.clearTimeout(timer)
  }, [failed, attempt])

  useEffect(() => {
    function keyboard(e: KeyboardEvent) {
      if (e.key === '/' && !album && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault()
        search.current?.focus()
      }
    }
    window.addEventListener('keydown', keyboard)
    return () => window.removeEventListener('keydown', keyboard)
  }, [album])

  const live = data.actions && !failed
  const albums = live ? found?.albums : data.albums
  function change<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value)
      setCount(PAGE)
    }
  }
  function layout(next: boolean) {
    setList(next)
    localStorage.setItem('library', next ? 'list' : 'grid')
  }
  function resize(next: string) {
    setSize(next)
    localStorage.setItem('covers', next)
  }
  const opened = album && (
    <Opened key={album} id={album} data={data} deleting={setDeleting} back={checking ? 'library/check' : 'library'} />
  )
  if (checking)
    return (
      <main className="wrap">
        {removal && <Removed removal={removal} dismiss={() => setDeleting(undefined)} />}
        <Check changed={event} />
        {opened}
      </main>
    )
  return (
    <main className="wrap">
      <div className="toolbar">
        <h1>
          Library {live && found && <span className="total">{found.total.toLocaleString()}</span>}
        </h1>
        {live && (
          <>
            <label className="search">
              <Search size={17} />
              <input
                ref={search}
                type="search"
                aria-label="Search"
                value={query}
                maxLength={200}
                placeholder="Search artist, album or track"
                onChange={(e) => change(setQuery)(e.target.value)}
              />
              {!query && <kbd>/</kbd>}
            </label>
            <select aria-label="Format" value={format} onChange={(e) => change(setFormat)(e.target.value)}>
              <option value="">All formats</option>
              {found?.formats.map((name) => <option key={name}>{name}</option>)}
            </select>
            <select aria-label="Order" value={order} onChange={(e) => change(setOrder)(e.target.value as Order)}>
              {Object.entries(orders).map(([key, name]) => (
                <option key={key} value={key}>
                  {name}
                </option>
              ))}
            </select>
          </>
        )}
        {!list && (
          <select aria-label="Cover size" title="Cover size" value={size} onChange={(e) => resize(e.target.value)}>
            {Object.entries(sizes).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        )}
        <div className="layout" role="group" aria-label="Layout">
          <button className="icon" aria-label="Grid" aria-pressed={!list} onClick={() => layout(false)}>
            <Grid2X2 size={16} />
          </button>
          <button className="icon" aria-label="List" aria-pressed={list} onClick={() => layout(true)}>
            <List size={17} />
          </button>
        </div>
        {live && (
          <a className="icon tool" href="#library/check" aria-label="Library check" title="Library check">
            <ListChecks size={18} />
          </a>
        )}
      </div>
      {removal && <Removed removal={removal} dismiss={() => setDeleting(undefined)} />}
      {!live && (
        <p className="requested" role="status">
          {data.actions
            ? 'The library cannot be read right now. These are the latest additions from the last snapshot.'
            : 'These are the latest additions from the last snapshot. Connect the worker to browse everything.'}
        </p>
      )}
      {!albums ? (
        <p role="status">Loading the library…</p>
      ) : !albums.length ? (
        <Empty search={live ? query || format : ''} label="No albums yet" />
      ) : (
        <div className={list ? 'albums panel' : 'grid ' + size}>
          {albums.map((item) => (
            <button key={item.id} onClick={() => (location.hash = 'library/' + item.id)}>
              <Art item={item} />
              <span className="identity">
                <strong>{title(item)}</strong>
                <span>{item.artist || 'Unknown artist'}</span>
              </span>
              {list && <span className="facet">{item.year}</span>}
              {list && <span className="facet">{item.format}</span>}
              <small title={timestamp(item.added)}>
                {order === 'year' && !list ? item.year : 'Added ' + relative(item.added)}
              </small>
            </button>
          ))}
        </div>
      )}
      {live && found && found.albums.length < found.total && (
        <button className="action more-albums" onClick={() => setCount(count + PAGE)}>
          Show more
        </button>
      )}
      {opened}
    </main>
  )
}

function quality(track: AlbumDetails['items'][number]) {
  // Depth is absent from lossy formats, where the bitrate says more.
  return [
    track.format,
    track.bitdepth ? track.bitdepth + ' bit' : track.bitrate && Math.round(track.bitrate / 1000) + ' kbps',
    track.samplerate && track.samplerate / 1000 + ' kHz',
  ]
    .filter(Boolean)
    .join(' · ')
}

/** The attempt that brought the album in. Beets can use the ID of a removed album again. */
function origin(jobs: Job[], album: Album) {
  const added = Date.parse(album.added || '') || 0
  return jobs.find((job) => job.album_id === album.id && Date.parse(job.updated || '') >= added - 1000)
}

function Opened({
  id,
  data,
  deleting,
  back,
}: {
  id: number
  data: State
  deleting: (id: string) => void
  back: string
}) {
  const [album, setAlbum] = useState<AlbumDetails>()
  const [failed, setFailed] = useState(0)
  const [version, setVersion] = useState(0)
  const snapshot = data.albums.find((item) => item.id === id)
  const close = () => (location.hash = back)
  useEffect(() => {
    if (!data.actions) return
    const request = new AbortController()
    read<AlbumDetails>('/api/library/' + id, request.signal)
      .then(setAlbum)
      .catch((error) => {
        if (!request.signal.aborted) setFailed(error instanceof Failed ? error.status : 503)
      })
    return () => request.abort()
  }, [id, data.actions, version])
  const shown = album || (failed !== 404 && snapshot)
  const job = shown && origin(data.jobs, shown)
  return (
    <Dialog close={close}>
      <button className="close icon" aria-label="Close details" onClick={close}>
        <X size={20} />
      </button>
      {shown && <Heading key={version} item={shown} />}
      {!shown && !failed && data.actions && <p role="status">Loading the album…</p>}
      {!shown && (failed || !data.actions) && (
        <div className="blank">
          <AlertCircle />
          {failed === 404 ? 'This album is no longer in the library' : 'This album cannot be read right now'}
        </div>
      )}
      {shown && (
        <div className="finding">
          Album #{shown.id} · Added {timestamp(shown.added)} <Release id={shown.release_id} />
          {album?.discogs_id && (
            <a
              className="release"
              href={'https://www.discogs.com/release/' + album.discogs_id}
              target="_blank"
              rel="noreferrer"
            >
              Discogs
            </a>
          )}
          {job ? (
            <a className="origin" href={'#activity/' + job.id}>
              <Badge job={job} /> See how it was imported <ChevronRight size={14} />
            </a>
          ) : (
            <p>No import of this album was recorded here. Its download, original tags and decision are unknown.</p>
          )}
        </div>
      )}
      {album && data.actions && <Repair album={album} repaired={() => setVersion(version + 1)} />}
      {album && <Tracks album={album} />}
      {album && data.actions && <Refresh album={album} written={() => setVersion(version + 1)} />}
      {job && (
        <details className="more">
          <summary>
            <FileMusic size={17} />
            Where it came from
            <ChevronRight size={16} />
          </summary>
          <Provenance job={job} />
        </details>
      )}
      {album && (
        <Delete
          album={album}
          source={job ? (job.folders.length ? job.folders : [job.source]) : []}
          requested={(request) => {
            deleting(request)
            close()
          }}
        />
      )}
    </Dialog>
  )
}

function Tracks({ album }: { album: AlbumDetails }) {
  const discs = new Set(album.items.map((track) => track.disc)).size > 1
  const qualities = new Set(album.items.map(quality))
  const missing = album.items.filter((track) => track.size === null).length
  return (
    <>
      <section className="matches tracks">
        <h3>
          Tracks <span className="total">{album.items.length}</span>
        </h3>
        {missing > 0 && <p className="problem">Missing files: {missing}</p>}
        <ol>
          {album.items.map((track, index) => (
            <li key={index}>
              <span>{[discs && track.disc, track.track].filter(Boolean).join('-')}</span>
              <span>
                <strong>{track.title || track.file}</strong>
                {track.artist && track.artist !== album.artist && <small>{track.artist}</small>}
                {qualities.size > 1 && <small>{quality(track)}</small>}
                {track.size === null && <small className="problem">File missing</small>}
              </span>
              <span>{duration(track.length)}</span>
            </li>
          ))}
        </ol>
      </section>
      <section className="more facts">
        {album.folders.map((folder) => (
          <p key={folder}>
            <Files size={15} />
            {folder}
          </p>
        ))}
        <dl>
          <dt>Quality</dt>
          <dd className="plain">{qualities.size > 1 ? 'Mixed' : [...qualities][0] || 'Unknown'}</dd>
          <dt>Size</dt>
          <dd className="plain">{megabytes(album.size)}</dd>
          {(['label', 'catalog', 'country'] as const).map(
            (key) =>
              album[key] && [
                <dt key={key}>{{ label: 'Label', catalog: 'Catalog no.', country: 'Country' }[key]}</dt>,
                <dd key={key + 'value'} className="plain">
                  {album[key]}
                </dd>,
              ],
          )}
        </dl>
      </section>
    </>
  )
}
