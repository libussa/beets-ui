import { useState } from 'react'
import { Clock3, Download, Inbox, RefreshCw, SkipForward } from 'lucide-react'
import type { Candidate, Choice, Job } from './data'

const errors: Record<string, string> = {
  already_decided: 'This attempt was already handled. Review the newer one.',
  superseded: 'There is a newer attempt for this album. Review that one.',
  not_reviewable: 'This attempt can no longer be accepted.',
  not_retryable: 'This source cannot be matched again from here.',
  unknown_job: 'The importer has no record of this attempt.',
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
async function request(
  job: Job,
  operation: 'accept' | 'retry' | 'decision',
  body?: object,
): Promise<string> {
  const unclear = operation === 'decision' ? unsaved : unknown
  let answer: { attempt: string; detail: string }
  let ok: boolean
  try {
    const response = await fetch(`/api/jobs/${job.id}/${operation}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Beets-UI': '1' },
      body: body && JSON.stringify(body),
    })
    answer = await response.json()
    ok = response.ok
  } catch {
    throw Error(unclear)
  }
  if (!ok) throw Error(errors[answer.detail] || unclear)
  return answer.attempt
}

export function Retry({ job, requested }: { job: Job; requested: (attempt: string) => void }) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function send() {
    setSending(true)
    setError('')
    try {
      requested(await request(job, 'retry'))
    } catch (problem) {
      setError((problem as Error).message)
      setSending(false)
    }
  }
  return (
    <div className="retry">
      <button className="action" disabled={sending} onClick={send}>
        <RefreshCw size={14} /> {sending ? 'Requesting…' : 'Match again'}
      </button>
      {error && <p className="problem">{error}</p>}
    </div>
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
            <SkipForward size={14} /> Ignore
          </button>
        </>
      )}
      {error && <p className="problem">{error}</p>}
    </div>
  )
}

export function Accept({
  job,
  match,
  accepted,
}: {
  job: Job
  match: Candidate
  accepted: (attempt: string) => void
}) {
  const [confirming, setConfirming] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function send() {
    setSending(true)
    setError('')
    try {
      accepted(await request(job, 'accept', { release: match.release_id }))
    } catch (problem) {
      setError((problem as Error).message)
      setSending(false)
    }
  }
  if (!confirming)
    return (
      <button className="action" onClick={() => setConfirming(true)}>
        <Download size={14} /> Import this release
      </button>
    )
  return (
    <div className="confirm" role="group" aria-label="Confirm import">
      <p>
        Import {files(match.mapping.length)} as <strong>{match.title}</strong> by {match.artist}?
        {match.missing!.length > 0 && ` The release has ${match.missing!.length} more that you do not have.`}
        {match.extra!.length > 0 && ` ${files(match.extra!.length)} will be left out of the library.`}
      </p>
      {error && <p className="problem">{error}</p>}
      <button className="action primary" autoFocus disabled={sending} onClick={send}>
        {sending ? 'Requesting…' : error ? 'Try again' : 'Import'}
      </button>
      <button className="action" disabled={sending} onClick={() => setConfirming(false)}>
        Cancel
      </button>
    </div>
  )
}
