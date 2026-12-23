import { useState } from 'react'
import { ArrowDownWideNarrow, Check, ChevronDown, ChevronRight, Disc3, Search, X } from 'lucide-react'
import { attention, type Job, type State, labels, relative, timestamp, title, useSearchKey } from './data'
import { Art, aside, Badge, description, JobDetails } from './Details'
import { Removals } from './Delete'
import { Dialog, Empty } from './Dialog'
import { RestoreAll, RetryAll } from './Accept'
import { type Page, pages } from './Header'

function group(job: Job) {
  if (job.set_aside) return job.set_aside.choice === 'ignored' ? 'Ignored' : 'Deferred'
  if (attention(job)) return 'Needs attention'
  return job.status === 'imported' ? 'Imported' : 'In progress'
}

function narrow() {
  return window.matchMedia('(max-width: 930px)').matches
}
function newest(a: Job, b: Job) {
  return (Date.parse(b.updated || '') || 0) - (Date.parse(a.updated || '') || 0)
}
export function Browser({ data, page, item }: { data: State; page: Page; item?: string }) {
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('Newest first')
  const [section, setSection] = useState('Needs attention')
  const [status, setStatus] = useState('')
  const [selected, setSelected] = useState(item)
  const [modal, setModal] = useState(item && narrow() ? item : undefined)
  const [attempt, setAttempt] = useState<string>()
  const search = useSearchKey(modal)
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
  function details(job: Job) {
    return (
      <JobDetails job={job} removals={data.removals} close={close} accepted={accepted} decided={() => decided(job)} />
    )
  }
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
            {details(active)}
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
          {details(opened)}
        </Dialog>
      )}
    </main>
  )
}
