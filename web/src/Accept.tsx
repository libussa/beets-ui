import { useState } from 'react'
import { Download } from 'lucide-react'
import type { Candidate, Job } from './data'

const errors: Record<string, string> = {
  already_decided: 'Another release was already chosen for this attempt.',
  superseded: 'There is a newer attempt for this album. Review that one.',
  not_reviewable: 'This attempt can no longer be accepted.',
  unknown_job: 'The importer has no record of this attempt.',
  unknown_release: 'This release was not part of the review.',
  worker_unavailable: 'The importer is not running. Nothing was imported.',
  worker_error: 'The importer refused the request. Nothing was imported.',
}
const unknown = 'No clear answer from the importer. Trying again is safe and never imports twice.'

function files(count: number) {
  return count === 1 ? '1 file' : count + ' files'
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
      const response = await fetch(`/api/jobs/${job.id}/accept`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Beets-UI': '1' },
        body: JSON.stringify({ release: match.release_id }),
      })
      const answer = await response.json()
      if (response.ok) return accepted(answer.attempt)
      setError(errors[answer.detail] || unknown)
    } catch {
      setError(unknown)
    }
    setSending(false)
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
