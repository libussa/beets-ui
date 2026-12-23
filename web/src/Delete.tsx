import { useState } from 'react'
import { Trash2, X } from 'lucide-react'
import { type AlbumDetails, megabytes, post, type Removal, timestamp, title } from './data'

const errors: Record<string, string> = {
  album_changed: 'This album changed since you opened it. Close it, open it again and check it.',
  unknown_album: 'This album is no longer in the library.',
  worker_unavailable: 'The importer is not running. Nothing was deleted.',
  worker_error: 'The importer refused the request. Nothing was deleted.',
}
const reasons: Record<string, string> = {
  album_changed: 'The album changed after you confirmed. Nothing was deleted.',
  outside_library: 'Some files are outside the music folder. Nothing was deleted.',
  source_in_library: 'The library uses the original download itself. Nothing was deleted.',
  shared_files: 'Another album uses the same files. Nothing was deleted.',
  not_writable: 'Beets may not delete these files. Nothing was deleted.',
  replacement_missing: 'The album that replaces it changed or is not complete. Nothing was deleted.',
  interrupted: 'The importer stopped before it began. Nothing was deleted.',
  nothing_deleted: 'Beets could not start, for example because the library was busy. Nothing was deleted.',
  partial_delete: 'Some files are gone, but the album is still listed. Delete it again to finish.',
  files_left: 'The album is gone from the library, but these files are still there.',
  outcome_unknown: 'Outcome unknown. Check the album in the library.',
}
const states = { queued: 'Waiting to delete', deleting: 'Deleting', deleted: 'Deleted', failed: 'Not deleted' }

function heading(removal: Removal) {
  if (removal.reason === 'partial_delete') return 'Partly deleted'
  if (removal.reason === 'files_left') return 'Removed from the library'
  if (removal.reason === 'outcome_unknown') return 'Outcome unknown for'
  return states[removal.status]
}

/** Files that Beets does not track, but deletes with the folder. */
export function Clutter({ album }: { album: AlbumDetails }) {
  return album.clutter?.length ? <> This also deletes {album.clutter.join(', ')}.</> : null
}

export function Delete({
  album,
  source,
  requested,
}: {
  album: AlbumDetails
  source: string[]
  requested: (id: string) => void
}) {
  const [asking, setAsking] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  async function send() {
    setSending(true)
    setError('')
    let problem = 'No clear answer from the importer. Check the library before trying again.'
    try {
      const response = await post(`/api/library/${album.id}/delete`, { revision: album.revision })
      const answer = await response.json()
      if (response.ok) return requested(answer.attempt)
      problem = errors[answer.detail] || problem
    } catch {
      // Keep the unclear outcome.
    }
    setError(problem)
    setSending(false)
  }
  return (
    <section className="more delete">
      {!asking ? (
        <button className="action danger" onClick={() => setAsking(true)}>
          <Trash2 size={14} /> Delete album
        </button>
      ) : (
        <div className="confirm" role="group" aria-label="Confirm deletion">
          <p>
            Delete{' '}
            <strong>
              {title(album)} by {album.artist || 'Unknown artist'}
            </strong>
            , {album.items.length} {album.items.length === 1 ? 'track' : 'tracks'}, {megabytes(album.size)}, from
            the library and from disk? This cannot be undone here.
            <Clutter album={album} />
          </p>
          <p>
            The original download, if you still have it, is not touched
            {source.length > 0 && ': ' + source.join(', ')}.{' '}
            {album.incremental
              ? 'Beets does not import the same folder twice by itself.'
              : 'Beets can import it again if the watcher sees it.'}
          </p>
          <button className="action danger" disabled={sending} onClick={send}>
            {sending ? 'Requesting…' : 'Delete for good'}
          </button>
          <button className="action" disabled={sending} onClick={() => setAsking(false)}>
            Cancel
          </button>
          {error && <p className="problem">{error}</p>}
        </div>
      )}
    </section>
  )
}

export function Outcome({ removal }: { removal: Removal }) {
  return (
    <>
      <span>
        {heading(removal)} <strong>{title(removal)}</strong> by {removal.artist || 'Unknown artist'}
      </span>
      {removal.reason && <p>{reasons[removal.reason] || removal.reason.replaceAll('_', ' ')}</p>}
      {removal.left.length > 0 && (
        <details>
          <summary>
            {removal.status === 'deleted' ? 'Other files left in the folder' : 'Files still there'}:{' '}
            {removal.left.length}
          </summary>
          <ul>
            {removal.left.map((path) => (
              <li key={path}>{path}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  )
}

export function Removed({ removal, dismiss }: { removal: Removal; dismiss: () => void }) {
  return (
    <div className="requested" role="status">
      <div className="outcome">
        <Outcome removal={removal} />
      </div>
      <button className="icon" aria-label="Dismiss" onClick={dismiss}>
        <X size={16} />
      </button>
    </div>
  )
}

export function Removals({ removals }: { removals: Removal[] }) {
  return (
    <details className="removals">
      <summary>
        <Trash2 size={15} /> Deletions <span className="total">{removals.length}</span>
      </summary>
      {removals.map((removal) => (
        <div className="outcome" key={removal.id}>
          <Outcome removal={removal} />
          <small>{timestamp(removal.at)}</small>
        </div>
      ))}
    </details>
  )
}
