import { type FormEvent, type ReactNode, useState } from 'react'
import { CirclePause, Clock3, Download, Inbox, Link, Play, RefreshCw, SkipForward } from 'lucide-react'
import { type Candidate, type Choice, type Job, post } from './data'

const errors: Record<string, string> = {
  already_decided: 'This attempt was already handled. Review the newer one.',
  superseded: 'There is a newer attempt for this album. Review that one.',
  not_reviewable: 'This attempt can no longer be imported.',
  not_retryable: 'This source cannot be matched again from here.',
  untitled: 'These files have no album title.',
  unknown_job: 'The importer has no record of this attempt.',
  unknown_album: 'That album is no longer one of the duplicates. Open this again.',
  unknown_release: 'This release was not part of the review.',
  worker_unavailable: 'The importer is not running. Nothing was imported.',
  worker_error: 'The importer refused the request. Nothing was imported.',
}
const unsaved = 'No clear answer, so this may not be saved. Try again.'
const unknown = 'No clear answer from the importer. Trying again is safe and never imports twice.'

function files(count: number) {
  return count === 1 ? '1 file' : count + ' files'
}

/** Returns the new attempt if there is one, or throws an explanation for the user. */
export async function request(
  job: Job,
  operation: 'accept' | 'as-is' | 'retry' | 'decision',
  body?: object,
): Promise<string> {
  const answer = await send(`/api/jobs/${job.id}/${operation}`, body, operation === 'decision' ? unsaved : unknown)
  return answer.attempt
}

async function send(url: string, body: object | undefined, unclear: string) {
  let answer: { attempt: string; detail: string }
  let ok: boolean
  try {
    const response = await post(url, body)
    answer = await response.json()
    ok = response.ok
  } catch {
    throw Error(unclear)
  }
  if (!ok) throw Error(errors[answer.detail] || unclear)
  return answer
}

/** Reads a MusicBrainz ID or a link to a release. Beets reads those of other
 * providers. Known links to something else, such as a release group, do not count. */
export function release(text: string) {
  const id = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
  const link = text.trim()
  const found = link.match(RegExp(`^(?:(?:https?://)?[\\w.]*musicbrainz\\.org/release/)?(${id})(?:[/?#].*)?$`, 'i'))?.[1]
  if (found) return found
  if (!/^(https?:\/\/)?[\w-]+(\.[\w-]+)+\/\S+$/i.test(link)) return
  if (/musicbrainz\.org\//i.test(link) || (/discogs\.com\//i.test(link) && !/\/release\/\d/.test(link))) return
  return /^https?:/i.test(link) ? link : 'https://' + link
}

export function Retry({ job, requested }: { job: Job; requested: (attempt: string) => void }) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [link, setLink] = useState<string>()
  async function send(named?: string) {
    setSending(true)
    setError('')
    try {
      requested(await request(job, 'retry', { release: named }))
    } catch (problem) {
      setError((problem as Error).message)
      setSending(false)
    }
  }
  function load(event: FormEvent) {
    event.preventDefault()
    const named = release(link!)
    if (named) send(named)
    else setError('Paste a link to a release, not to a release group, master or recording.')
  }
  return (
    <div className="retry">
      {link === undefined ? (
        <>
          <button className="action" disabled={sending} onClick={() => send()}>
            <RefreshCw size={14} /> {sending ? 'Requesting…' : 'Match again'}
          </button>
          <button className="action" disabled={sending} onClick={() => setLink('')}>
            <Link size={14} /> Use a release link
          </button>
        </>
      ) : (
        <form onSubmit={load}>
          <input
            autoFocus
            aria-label="Release link"
            placeholder="https://musicbrainz.org/release/…"
            value={link}
            onChange={(event) => setLink(event.target.value)}
          />
          <button className="action primary" disabled={sending || !link.trim()}>
            {sending ? 'Requesting…' : 'Review'}
          </button>
          <button
            type="button"
            className="action"
            disabled={sending}
            onClick={() => {
              setLink(undefined)
              setError('')
            }}
          >
            Cancel
          </button>
        </form>
      )}
      {error && <p className="problem">{error}</p>}
    </div>
  )
}

const waiting = ['missed', 'provider_failure', 'interrupted', 'historical_skip']

/** Sends the same request for every album listed, one after the other. */
function All({ jobs, text, label, send }: { jobs: Job[]; text: string; label: string; send: (job: Job) => Promise<unknown> }) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function start() {
    setSending(true)
    setError('')
    let failed = ''
    for (const job of jobs) {
      try {
        await send(job)
      } catch (problem) {
        failed = (problem as Error).message
        // The others would meet the same problem.
        if ([errors.worker_unavailable, unknown, unsaved].includes(failed)) break
      }
    }
    setError(failed)
    setSending(false)
  }
  if (jobs.length < 2 && !sending && !error) return null
  return (
    <div className="bulk">
      <span>{error || text}</span>
      {jobs.length > 0 && (
        <button className="action" disabled={sending} onClick={start}>
          {sending ? 'Requesting…' : `${label} ${jobs.length}`}
        </button>
      )}
    </div>
  )
}

/** Matches every album that was never looked up, or whose lookup failed. */
export function RetryAll({ jobs }: { jobs: Job[] }) {
  const found = jobs.filter((job) => job.retryable && waiting.includes(job.reason || ''))
  return (
    <All
      jobs={found}
      text={`${found.length} albums are not matched yet. Matching never imports.`}
      label="Match all"
      send={(job) => request(job, 'retry')}
    />
  )
}

/** Brings every ignored or deferred album listed back to the inbox. */
export function RestoreAll({ jobs }: { jobs: Job[] }) {
  return (
    <All
      jobs={jobs}
      text="Search to bring back only some of them."
      label="Move back all"
      send={(job) => request(job, 'decision', { choice: null })}
    />
  )
}

export function Pause({ paused }: { paused: boolean }) {
  const [sent, setSent] = useState<boolean>()
  const [error, setError] = useState('')
  const waiting = sent !== undefined && sent !== paused
  async function toggle(menu: HTMLDetailsElement | null) {
    setSent(!paused)
    setError('')
    try {
      await send('/api/pause', { paused: !paused }, 'No clear answer from the importer. Try again.')
      if (menu) menu.open = false // It would cover the notice.
    } catch (problem) {
      setSent(undefined)
      setError((problem as Error).message)
    }
  }
  const Icon = paused ? Play : CirclePause
  return (
    <>
      <button className="action" disabled={waiting} onClick={(e) => toggle(e.currentTarget.closest('details'))}>
        <Icon size={14} /> {paused ? 'Resume imports' : 'Pause imports'}
      </button>
      {error && <p className="problem">{error}</p>}
    </>
  )
}

/** Decisions stay in this service, so they work without the importer. */
export function Decide({ job, decided }: { job: Job; decided: () => void }) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function send(choice: Choice | null) {
    setSending(true)
    setError('')
    try {
      await request(job, 'decision', { choice })
      decided()
    } catch (problem) {
      setError((problem as Error).message)
    }
    setSending(false)
  }
  return (
    <div className="decide">
      {job.set_aside ? (
        <button className="action" disabled={sending} onClick={() => send(null)}>
          <Inbox size={14} /> Move back to inbox
        </button>
      ) : (
        <>
          <button className="action" disabled={sending} onClick={() => send('deferred')}>
            <Clock3 size={14} /> Defer for a week
          </button>
          <button className="action" disabled={sending} onClick={() => send('ignored')}>
            <SkipForward size={14} /> {job.status === 'duplicate' ? 'Keep existing' : 'Ignore'}
          </button>
        </>
      )}
      {error && <p className="problem">{error}</p>}
    </div>
  )
}

type Importing = { job: Job; accepted: (attempt: string) => void }

export function Accept({ job, match, accepted }: Importing & { match: Candidate }) {
  return (
    <Import
      label="Import this release"
      send={() => request(job, 'accept', { release: match.release_id, provider: match.provider })}
      accepted={accepted}
    >
      Import {files(match.mapping.length)} as <strong>{match.title}</strong> by {match.artist}, from {match.provider}?
      {match.missing!.length > 0 && ` The release has ${match.missing!.length} more that you do not have.`}
      {match.extra!.length > 0 && ` ${files(match.extra!.length)} will be left out of the library.`}
    </Import>
  )
}

/** Names the album Beets would store, which can differ from the first track. */
export function AsIs({ job, accepted }: Importing) {
  const { artist, title, mixed, unread } = job.as_is!
  if (!title)
    return <p>Tag these files with an album title to import them as-is, then match again.</p>
  return (
    <Import label="Import as-is" send={() => request(job, 'as-is')} accepted={accepted}>
      Import {files(job.tracks!)} with their current tags, as <strong>{title}</strong> by{' '}
      {artist || 'an unknown artist'}? No release will be matched.
      {mixed && ' The tracks name different albums, but will be kept together.'}
      {unread > 0 && ` ${files(unread)} could not be read and will be left out.`}
    </Import>
  )
}

export function Import({
  label,
  confirm = 'Import',
  danger,
  send,
  accepted,
  children,
}: {
  label: string
  confirm?: string
  danger?: boolean
  send: () => Promise<string>
  accepted: (attempt: string) => void
  children: ReactNode
}) {
  const [confirming, setConfirming] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function submit() {
    setSending(true)
    setError('')
    try {
      accepted(await send())
    } catch (problem) {
      setError((problem as Error).message)
      setSending(false)
    }
  }
  if (!confirming)
    return (
      <button className={'action' + (danger ? ' danger' : '')} onClick={() => setConfirming(true)}>
        <Download size={14} /> {label}
      </button>
    )
  return (
    <div className="confirm" role="group" aria-label="Confirm import">
      <p>{children}</p>
      {error && <p className="problem">{error}</p>}
      <button
        className={'action ' + (danger ? 'danger' : 'primary')}
        autoFocus={!danger}
        disabled={sending}
        onClick={submit}
      >
        {sending ? 'Requesting…' : error ? 'Try again' : confirm}
      </button>
      <button className="action" disabled={sending} onClick={() => setConfirming(false)}>
        Cancel
      </button>
    </div>
  )
}
