import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity,
  ArrowDownWideNarrow,
  Check,
  ChevronDown,
  ChevronRight,
  Disc3,
  Inbox,
  Moon,
  Search,
  Sun,
  X,
} from 'lucide-react'
import { attention, type Job, type State, labels, relative, stuck, timestamp, title, useFeed } from './data'
import { Art, aside, Badge, description, JobDetails } from './Details'
import { Removals } from './Delete'
import { Dialog, Empty } from './Dialog'
import { Pause, RestoreAll, RetryAll } from './Accept'
import { Library } from './Library'
import './styles.css'

const pages = { inbox: 'Inbox', activity: 'Activity', library: 'Library' }
type Page = keyof typeof pages
const navIcons = { inbox: Inbox, activity: Activity, library: Disc3 }
/** The page, and an album or import to open on it. */
function pageFromHash(): { page: Page; item?: string } {
  const [page, ...rest] = location.hash.slice(1).split('/')
  const item = rest.join('/')
  return page === 'activity' || page === 'library' ? { page, item } : { page: 'inbox' }
}
function group(job: Job) {
  if (job.set_aside) return job.set_aside.choice === 'ignored' ? 'Ignored' : 'Deferred'
  if (attention(job)) return 'Needs attention'
  return job.status === 'imported' ? 'Imported' : 'In progress'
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
        {data?.actions && !data.paused && <Pause paused={false} />}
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

function narrow() {
  return window.matchMedia('(max-width: 930px)').matches
}
function newest(a: Job, b: Job) {
  return (Date.parse(b.updated || '') || 0) - (Date.parse(a.updated || '') || 0)
}
function Browser({ data, page, item }: { data: State; page: Page; item?: string }) {
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('Newest first')
  const [section, setSection] = useState('Needs attention')
  const [status, setStatus] = useState('')
  const [selected, setSelected] = useState(item)
  const [modal, setModal] = useState(item && narrow() ? item : undefined)
  const [attempt, setAttempt] = useState<string>()
  const search = useRef<HTMLInputElement>(null)
  const inbox = page === 'inbox'
  const jobs = data.jobs.filter((j) => !inbox || (j.current && j.status !== 'imported'))
  function matches(job: Job) {
    const fields = [job.artist, title(job), job.year, job.format, job.source, description(job), labels[job.status]]
    return fields.join(' ').toLowerCase().includes(query.trim().toLowerCase())
  }
  function sort(a: Job, b: Job) {
    if (order === 'Artist A–Z') return a.artist.localeCompare(b.artist)
    return order === 'Newest first' ? newest(a, b) : newest(b, a)
  }
  const visible = jobs
    .filter((j) => matches(j) && (inbox ? group(j) === section : !status || j.status === status))
    .sort(sort)
  const active = visible.find((j) => j.id === selected) || visible[0]
  const opened = visible.find((j) => j.id === modal)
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
    if (narrow()) setModal(job.id)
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
          {!inbox && data.removals.length > 0 && <Removals removals={data.removals} />}
          {inbox && section === 'Needs attention' && accepted && <RetryAll jobs={visible} />}
          {inbox && (section === 'Ignored' || section === 'Deferred') && (
            <RestoreAll key={section} jobs={visible} />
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
              removals={data.removals}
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
      {opened && (
        <Dialog close={close}>
          <JobDetails
            job={opened}
            removals={data.removals}
            close={close}
            accepted={accepted}
            decided={() => decided(opened)}
          />
        </Dialog>
      )}
    </main>
  )
}
/** What keeps imports from running, or from being held back as asked. */
function Notices({ data }: { data: State }) {
  const { paused, importer } = data
  const down = importer === 'down'
  return (
    <>
      {(paused || down) && (
        <div className="paused wrap" role="status">
          <span>
            {down ? (
              <>
                <strong>The importer is not answering.</strong>{' '}
                {paused
                  ? 'Your pause does not hold new downloads back until it returns.'
                  : 'What you ask for here cannot run until it returns.'}
              </>
            ) : importer === 'free' ? (
              <>
                <strong>Pausing imports…</strong> An import that is running finishes first, and another may still
                start.
              </>
            ) : (
              <>
                <strong>Imports are paused.</strong> New downloads wait until you resume. Anything you ask for here
                still runs.
              </>
            )}
          </span>
          {data.actions && paused && !down && <Pause paused />}
        </div>
      )}
      {stuck(data.jobs).map((job) => (
        <div className="paused wrap" role="status" key={job.id}>
          <span>
            <strong>An import may be stuck.</strong> {title(job)} last reported on {timestamp(job.updated)}. Other
            imports may wait for it. Check Beets and its log, as nothing is stopped automatically.
          </span>
          <a className="action" href={'#activity/' + job.id}>
            Show it
          </a>
        </div>
      ))}
    </>
  )
}
function App() {
  const feed = useFeed()
  const [{ page, item }, setPage] = useState(pageFromHash)
  const [, tick] = useState(0)
  useEffect(() => {
    const navigate = () => {
      const next = pageFromHash()
      setPage((last) => {
        // Opening or closing an album keeps the place in the list.
        if (last.page !== next.page) window.scrollTo(0, 0)
        return next
      })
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
      {feed.data && <Notices data={feed.data} />}
      {feed.data ? (
        page === 'library' ? (
          <Library
            data={feed.data}
            album={Number(item?.replace('check/', '')) || undefined}
            checking={!!item?.startsWith('check')}
          />
        ) : (
          <Browser key={page + item} data={feed.data} page={page} item={item} />
        )
      ) : (
        !feed.failed && <p role="status">Loading imports…</p>
      )}
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
