import { useEffect, useState } from 'react'
import { Activity, ChevronDown, Disc3, Inbox, Moon, Sun } from 'lucide-react'
import { type State, stuck, timestamp, title, useFeed } from './data'
import { Pause } from './Accept'
import { Notify } from './Notify'

export const pages = { inbox: 'Inbox', activity: 'Activity', library: 'Library' }
export type Page = keyof typeof pages
const navIcons = { inbox: Inbox, activity: Activity, library: Disc3 }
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
          {data?.watch && (
            <>
              <dt>New downloads</dt>
              <dd>
                {!data.watch.error
                  ? 'Watched'
                  : data.watch.error === 'empty'
                    ? 'Watched once the folder has something in it'
                    : 'Not watched right now'}
              </dd>
            </>
          )}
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
export function Header({ page, feed }: { page: Page; feed: ReturnType<typeof useFeed> }) {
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
        <Notify />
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

const unwatched = {
  missing: 'cannot be found. Is its disk mounted?',
  failed: 'could not be read. The log of Beets says more.',
  stalled: 'did not answer for some time.',
}

/** What keeps imports from running, or from being held back as asked. */
export function Notices({ data }: { data: State }) {
  const { paused, importer, watch } = data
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
            ) : importer === 'held' ? (
              <>
                <strong>Imports are paused.</strong> New downloads wait until you resume. Anything you ask for here
                still runs.
              </>
            ) : (
              <>
                <strong>A pause was asked for.</strong> Whether the importer holds new downloads back is not known.
              </>
            )}
          </span>
          {data.actions && paused && !down && <Pause paused />}
        </div>
      )}
      {watch?.error && watch.error !== 'empty' && (
        <div className="paused wrap" role="status">
          <span>
            <strong>New downloads are not imported right now.</strong> {watch.folder || 'The download folder'}{' '}
            {unwatched[watch.error]} {watch.at && `Last seen on ${timestamp(watch.at)}. `}
            Nothing is lost, as the worker catches up afterwards.
          </span>
        </div>
      )}
      {data.plugins && data.plugins !== data.version && (
        <div className="paused wrap" role="status">
          <span>
            <strong>Update the UI and its plugins together.</strong> The UI is version {data.version}, the plugins in
            Beets are {data.plugins}. Some things may not work until both are the same.
          </span>
          <a className="action" href="https://github.com/libussa/beets-ui#update" target="_blank" rel="noreferrer">
            How to update
          </a>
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
