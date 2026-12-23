import { useEffect, useRef, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity,
  ArrowDownWideNarrow,
  Check,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Disc3,
  Inbox,
  Moon,
  Search,
  Sun,
  X,
} from 'lucide-react'
import { type Album, attention, type Job, type State, labels, relative, timestamp, title, useFeed } from './data'
import { Art, aside, Badge, description, Heading, JobDetails, Release } from './Details'
import './styles.css'

const pages = { inbox: 'Inbox', activity: 'Activity', recent: 'Recently added' }
type Page = keyof typeof pages
const navIcons = { inbox: Inbox, activity: Activity, recent: Disc3 }
function pageFromHash(): Page {
  const page = location.hash.slice(1)
  return page === 'activity' || page === 'recent' ? page : 'inbox'
}
function group(job: Job) {
  if (job.set_aside) return job.set_aside.choice === 'ignored' ? 'Ignored' : 'Deferred'
  if (attention(job)) return 'Needs attention'
  return job.status === 'imported' ? 'Imported' : 'In progress'
}

function Dialog({ children, close }: { children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label="Album details"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div className="detail">{children}</div>
    </dialog>
  )
}

function Health({ data, connected, failed }: ReturnType<typeof useFeed>) {
  const health = data?.health
  const warning = failed || !connected || !!health?.errors
  return (
    <details className="health">
      <summary>
        <i className={warning ? 'warn' : ''} />
        {failed
          ? 'Disconnected'
          : !connected
            ? 'Connecting'
            : health?.errors
              ? 'Feed errors'
              : data?.demo
                ? 'Demo mode'
                : 'Live updates'}
        <ChevronDown size={14} />
      </summary>
      <div className="popup">
        <h3>Importer health</h3>
        {data?.demo && <p>Showing sample data. No library is connected.</p>}
        <dl>
          <dt>Event stream</dt>
          <dd>{connected ? 'Connected' : 'Reconnecting'}</dd>
          <dt>Last import event</dt>
          <dd>{health?.last_event ? timestamp(health.last_event) : 'None yet'}</dd>
          <dt>Library snapshot</dt>
          <dd>{health?.last_snapshot ? timestamp(health.last_snapshot) : 'None yet'}</dd>
          <dt>Feed errors</dt>
          <dd>{health?.errors ?? 'Unknown'}</dd>
        </dl>
        <p>
          The stream tracks updates from the web service. Importer activity is based on the last report.
        </p>
      </div>
    </details>
  )
}
function Header({ page, feed }: { page: Page; feed: ReturnType<typeof useFeed> }) {
  const [light, setLight] = useState(localStorage.getItem('theme') === 'light')
  useEffect(() => {
    document.documentElement.dataset.theme = light ? 'light' : 'dark'
    localStorage.setItem('theme', light ? 'light' : 'dark')
  }, [light])
  return (
    <header>
      <div className="wrap">
        <a className="brand" href="#inbox">
          <img src="/beets.svg" alt="" width="34" />
          beets
        </a>
        <nav>
          {(Object.keys(pages) as Page[]).map((key) => {
            const Icon = navIcons[key]
            return (
              <a key={key} href={'#' + key} aria-current={page === key ? 'page' : undefined}>
                <Icon size={17} />
                {pages[key]}
              </a>
            )
          })}
        </nav>
        <Health {...feed} />
        <button
          className="icon theme"
          aria-label={'Use ' + (light ? 'dark' : 'light') + ' theme'}
          onClick={() => setLight(!light)}
        >
          {light ? <Moon size={18} /> : <Sun size={18} />}
        </button>
      </div>
    </header>
  )
}

function recentOrder(a: Job | Album, b: Job | Album) {
  const time = (item: Job | Album) => Date.parse('added' in item ? item.added : item.updated || '') || 0
  const albumTie = typeof a.id === 'number' && typeof b.id === 'number' ? b.id - a.id : 0
  return time(b) - time(a) || albumTie
}
function Browser({ data, page }: { data: State; page: Page }) {
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('Newest first')
  const [section, setSection] = useState('Needs attention')
  const [status, setStatus] = useState('')
  const [selected, setSelected] = useState<string>()
  const [modal, setModal] = useState<string | number>()
  const [attempt, setAttempt] = useState<string>()
  const search = useRef<HTMLInputElement>(null)
  const inbox = page === 'inbox'
  const recent = page === 'recent'
  const jobs = data.jobs.filter((j) => !inbox || (j.current && j.status !== 'imported'))
  function matches(item: Album | Job) {
    const fields = [item.artist, title(item), item.year, item.format]
    if ('source' in item) fields.push(item.source, description(item), labels[item.status])
    return fields.join(' ').toLowerCase().includes(query.trim().toLowerCase())
  }
  function sort(a: Job | Album, b: Job | Album) {
    if (order === 'Artist A–Z') return a.artist.localeCompare(b.artist)
    return order === 'Newest first' ? recentOrder(a, b) : recentOrder(b, a)
  }
  const visible = jobs
    .filter((j) => matches(j) && (inbox ? group(j) === section : !status || j.status === status))
    .sort(sort)
  const albums = data.albums.filter(matches).sort(sort)
  const active = visible.find((j) => j.id === selected) || visible[0]
  const opened = recent ? albums.find((a) => a.id === modal) : visible.find((j) => j.id === modal)
  const close = () => setModal(undefined)
  const requested = attempt && data.jobs.find((j) => j.id === attempt)
  const accepted = data.actions
    ? (id: string) => {
        setAttempt(id)
        setSelected(id)
        close()
      }
    : null
  function decided(job: Job) {
    setAttempt(job.id)
    // Continue with the next album, as this one is about to leave the list.
    if (inbox) setSelected(visible[visible.indexOf(job) + 1]?.id)
    close()
  }
  useEffect(() => {
    function keyboard(e: KeyboardEvent) {
      if (e.key === '/' && !modal && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault()
        search.current?.focus()
      }
    }
    window.addEventListener('keydown', keyboard)
    return () => window.removeEventListener('keydown', keyboard)
  }, [modal])
  function choose(job: Job) {
    setSelected(job.id)
    if (window.matchMedia('(max-width: 930px)').matches) setModal(job.id)
  }
  return (
    <main className="wrap">
      <div className="toolbar">
        <h1>{pages[page]}</h1>
        <label className="search">
          <Search size={17} />
          <input
            ref={search}
            type="search"
            aria-label="Search"
            value={query}
            placeholder="Search artist or album"
            onChange={(e) => setQuery(e.target.value)}
          />
          {!query && <kbd>/</kbd>}
        </label>
        <details className="sort">
          <summary>
            <ArrowDownWideNarrow size={16} />
            {order}
            <ChevronDown size={14} />
          </summary>
          <div className="popup">
            {['Newest first', 'Oldest first', 'Artist A–Z'].map((o) => (
              <button
                key={o}
                onClick={(e) => {
                  setOrder(o)
                  e.currentTarget.closest('details')!.open = false
                }}
              >
                {o}
                {order === o && <Check size={15} />}
              </button>
            ))}
          </div>
        </details>
      </div>
      {requested && (
        <div className="requested" role="status">
          <Badge job={requested} />
          <span>
            <strong>{title(requested)}</strong>
            {requested.set_aside
              ? ' · ' + aside(requested)
              : description(requested) !== labels[requested.status] && ' · ' + description(requested)}
          </span>
          <button className="icon" aria-label="Dismiss" onClick={() => setAttempt(undefined)}>
            <X size={16} />
          </button>
        </div>
      )}
      {recent ? (
        albums.length ? (
          <div className="grid">
            {albums.map((item) => (
              <button key={item.id} onClick={() => setModal(item.id)}>
                <Art item={item} />
                <strong>{title(item)}</strong>
                <span>{item.artist}</span>
                <small title={timestamp(item.added)}>Added {relative(item.added)}</small>
              </button>
            ))}
          </div>
        ) : (
          <Empty search={query} label="No recent additions" />
        )
      ) : (
        <div className="workspace">
          <section className="queue panel">
            {inbox ? (
              <div className="tabs">
                {['Needs attention', 'In progress', 'Deferred', 'Ignored'].map((key) => (
                  <button
                    key={key}
                    aria-pressed={section === key}
                    onClick={() => {
                      setSection(key)
                      setSelected(undefined)
                    }}
                  >
                    {key}
                    <span className="total">
                      {jobs.filter((j) => group(j) === key && matches(j)).length}
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="activity-filter">
                <h3>
                  Import history <span className="total">{visible.length}</span>
                </h3>
                <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
                  <option value="">All statuses</option>
                  {Object.entries(labels).map(([v, name]) => (
                    <option key={v} value={v}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {visible.length === 0 && (
              <Empty
                search={query}
                label={
                  inbox && section === 'Needs attention' ? 'Nothing needs attention' : 'No imports here'
                }
              />
            )}
            {visible.map((job) => (
              <button
                className="row"
                key={job.id}
                aria-pressed={active.id === job.id}
                onClick={() => choose(job)}
              >
                <Art item={job} />
                <span className="identity">
                  <strong>{title(job)}</strong>
                  <span>{job.artist || 'Unknown artist'}</span>
                </span>
                <Badge job={job} />
                <time title={timestamp(job.updated)}>{relative(job.updated)}</time>
                <ChevronRight className="arrow" size={16} />
              </button>
            ))}
          </section>
          {active ? (
            <aside className="detail panel" aria-label="Selected import" key={active.id}>
              <JobDetails
                job={active}
                close={close}
                accepted={accepted}
                decided={() => decided(active)}
              />
            </aside>
          ) : (
            <aside className="panel blank">
              <Disc3 size={44} strokeWidth={1.2} />
              No import selected
            </aside>
          )}
        </div>
      )}
      {opened && (
        <Dialog close={close}>
          {'history' in opened ? (
            <JobDetails
              job={opened}
              close={close}
              accepted={accepted}
              decided={() => decided(opened)}
            />
          ) : (
            <>
              <button className="close icon" aria-label="Close details" onClick={close}>
                <X size={20} />
              </button>
              <Heading item={opened} />
              <div className="finding">
                Album #{opened.id} · Added {timestamp(opened.added)} <Release id={opened.release_id} />
              </div>
            </>
          )}
        </Dialog>
      )}
    </main>
  )
}
function Empty({ search, label }: { search: string; label: string }) {
  return (
    <div className="blank">
      {search ? <Search /> : <CircleCheck />}
      {search ? 'No matching results' : label}
    </div>
  )
}
function App() {
  const feed = useFeed()
  const [page, setPage] = useState(pageFromHash)
  const [, tick] = useState(0)
  useEffect(() => {
    const navigate = () => {
      setPage(pageFromHash())
      window.scrollTo(0, 0)
    }
    const closeMenus = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key !== 'Escape') return
      document.querySelectorAll<HTMLDetailsElement>('.sort[open],.health[open]').forEach((menu) => {
        if (event instanceof KeyboardEvent || !menu.contains(event.target as Node)) menu.open = false
      })
    }
    const timer = window.setInterval(() => tick((t) => t + 1), 30000)
    window.addEventListener('hashchange', navigate)
    document.addEventListener('click', closeMenus)
    document.addEventListener('keydown', closeMenus)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('hashchange', navigate)
      document.removeEventListener('click', closeMenus)
      document.removeEventListener('keydown', closeMenus)
    }
  }, [])
  useEffect(() => {
    document.title = pages[page] + ' · beets'
  }, [page])
  return (
    <>
      <Header page={page} feed={feed} />
      {feed.failed && <p role="alert">Cannot refresh the import feed. Retrying…</p>}
      {feed.data ? (
        <Browser key={page} data={feed.data} page={page} />
      ) : (
        !feed.failed && <p role="status">Loading imports…</p>
      )}
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
