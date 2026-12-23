import { useState } from 'react'
import {
  AlertCircle,
  BadgeCheck,
  ChevronDown,
  ChevronRight,
  Clock3,
  Copy,
  Disc3,
  ExternalLink,
  FileMusic,
  Files,
  Info,
  ListMusic,
  LoaderCircle,
  Search,
  X,
} from 'lucide-react'
import { Accept, AsIs, Decide, Retry } from './Accept'
import { Comparison, differences, SearchLinks } from './Compare'
import { Outcome } from './Delete'
import { Duplicates } from './Duplicate'
import { type Album, attention, type Candidate, deletion, type Job, labels, type Removal, summary, timestamp, title } from './data'

const icons = {
  needs_review: Info,
  duplicate: Copy,
  failed: AlertCircle,
  imported: BadgeCheck,
  matching: Search,
  waiting: Clock3,
  queued: ListMusic,
  importing: LoaderCircle,
}
const reasons: Record<string, string> = {
  weak: 'No strong match',
  strong_match: 'Strong match, ready to import',
  no_match: 'No candidates found',
  source_changed: 'Source files changed',
  provider_failure: 'Metadata lookup failed',
  duplicate: 'Already in the library',
  missing_origin: 'Missing origin.yaml',
  historical_skip: 'Previously skipped',
  missed: 'Never imported',
  release_missing: 'Release unavailable',
  release_loaded: 'Release loaded, ready to review',
  source_missing: 'Source missing',
  possible_match: 'Possible library match',
  incomplete: 'Incomplete import',
  command_failed: 'Import command failed',
  no_task: 'No task created',
  empty_results: 'No results · provider status unknown',
  skipped: 'Skipped by Beets',
  release_changed: 'Release changed since the review',
  interrupted: 'Interrupted before anything was imported',
  partial_import: 'Partly imported, needs cleanup in Beets',
  recovered: 'Confirmed after an interruption',
  source_in_library: 'The library already uses these files',
  outcome_unknown: 'Outcome unknown, check the library',
  same_folder: 'Both albums would share a folder. Nothing was imported',
  album_changed: 'The album in the library changed. Compare again',
  outside_library: 'The existing album has files outside the music folder. Nothing was imported',
  shared_files: 'Another album uses the files of the existing one. Nothing was imported',
  not_writable: 'Beets may not delete the existing album. Nothing was imported',
}
export function description(job: Job) {
  return (job.reason && (reasons[job.reason] || job.reason.replaceAll('_', ' '))) || labels[job.status]
}
export function aside(job: Job) {
  if (!job.set_aside) return ''
  const { choice, until } = job.set_aside
  if (choice === 'ignored') return 'Ignored until its files change'
  const day = new Date(until!).toLocaleDateString(undefined, { dateStyle: 'medium' })
  return `Deferred until ${day}, or until its files change`
}
export function Badge({ job }: { job: Job }) {
  const Icon = icons[job.status]
  return (
    <span className={'badge ' + job.status}>
      <Icon size={14} />
      {labels[job.status]}
    </span>
  )
}
export function Art({ item }: { item: Job | Album }) {
  const [broken, setBroken] = useState('')
  return item.artwork && item.artwork !== broken ? (
    <img
      className="cover"
      alt=""
      src={item.artwork}
      loading="lazy"
      onError={() => setBroken(item.artwork!)}
    />
  ) : (
    <span className="cover fallback">
      <Disc3 />
    </span>
  )
}
export function Heading({ item }: { item: Job | Album }) {
  return (
    <div className="sleeve">
      <Art item={item} />
      <div>
        <h2>{title(item)}</h2>
        <p>{item.artist || 'Unknown artist'}</p>
        <small>{summary(item)}</small>
      </div>
    </div>
  )
}
export function Release({ id }: { id: string | null }) {
  return (
    id &&
    /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id) && (
      <a
        className="release"
        href={'https://musicbrainz.org/release/' + id}
        target="_blank"
        rel="noreferrer"
      >
        MusicBrainz <ExternalLink size={13} />
      </a>
    )
  )
}
type Accepting = ((attempt: string) => void) | null

function Match({ job, match, accepted }: { job: Job; match: Candidate; accepted: Accepting }) {
  const similarity = Math.max(0, 100 * (1 - match.distance))
  const fields = [
    match.year,
    match.country,
    match.label,
    match.edition,
    match.tracks && match.tracks + ' tracks',
  ]
  const found = differences(job, match)
  const chosen = job.status === 'imported' && !!match.release_id && match.release_id === job.release_id
  return (
    <details className="match" open={job.reason === 'release_loaded'}>
      <summary>
        <span className="edition">
          <strong>{match.title || match.artist || 'Unknown release'}</strong>
          <small>{fields.filter(Boolean).join(' · ') || match.artist}</small>
          {chosen && <small className="chosen">Imported release</small>}
          {found.length > 0 && <small className="differences">{found.join(' · ')}</small>}
        </span>
        <span className="score" title={'Similarity · Beets distance ' + match.distance.toFixed(4)}>
          {similarity.toFixed(1)}%
        </span>
        <ChevronDown size={16} />
      </summary>
      <div className="match-data">
        <p>{[match.artist, match.catalog].filter(Boolean).join(' · ')}</p>
        <p>Distance {match.distance.toFixed(4)}</p>
        <Comparison job={job} match={match} />
        {match.url && !match.release_id ? (
          <a className="release" href={match.url} target="_blank" rel="noreferrer">
            {match.provider || 'Release page'} <ExternalLink size={13} />
          </a>
        ) : (
          <Release id={match.release_id} />
        )}
        {accepted && job.acceptable && match.release_id && match.missing && match.extra && (
          <Accept job={job} match={match} accepted={accepted} />
        )}
      </div>
    </details>
  )
}

export function JobDetails({
  job,
  removals,
  close,
  accepted,
  decided,
}: {
  job: Job
  removals: Removal[]
  close: () => void
  accepted: Accepting
  decided: () => void
}) {
  const gone = deletion(job, removals)
  const old = job.status === 'imported' && typeof job.request?.existing === 'object' && job.request.existing
  const replaced = old && removals.find((removal) => removal.id === job.removal)
  const comparing =
    job.current && job.duplicates.length > 0 && !!accepted && (job.status === 'duplicate' || job.reason === 'possible_match')
  const importable = job.acceptable && job.candidates.some((match) => match.release_id)
  return (
    <>
      <button className="close icon" aria-label="Close details" onClick={close}>
        <X size={20} />
      </button>
      <Heading item={job} />
      <section className="finding" aria-label="Outcome">
        <Badge job={job} />
        {description(job) !== labels[job.status] && <span>{description(job)}</span>}
        {job.duplicates.length > 0 && !comparing && <p>Library IDs {job.duplicates.join(', ')}</p>}
        {job.current && job.reason === 'missed' && (
          <p>This download was found on disk, but no import of it was recorded. Match it to choose a release.</p>
        )}
        {job.reason === 'partial_import' && (
          <p>
            Remove this album from Beets without deleting files, then try again. It can still point at the
            original download.
          </p>
        )}
        {job.current && job.retry_at && !job.set_aside && (
          <p>
            The importer will try again after {timestamp(job.retry_at)}.{' '}
            {job.auto_import ? 'It imports a strong match. Anything else waits for you.' : 'This never imports.'}
          </p>
        )}
        {job.current && job.reason === 'provider_failure' && !job.retry_at && job.retries > 0 && !job.set_aside && (
          <p>Automatic retries stopped after {job.retries}.</p>
        )}
        {job.album_id &&
          (gone ? (
            <p>Deleted from the library on {timestamp(gone.at)}</p>
          ) : (
            <a className="release" href={'#library/' + job.album_id}>
              Album #{job.album_id} in the library
            </a>
          ))}
        <Release id={job.release_id} />
        {old && (
          <div className="outcome">
            {replaced ? (
              <Outcome removal={replaced} />
            ) : (
              <p>
                The album it was to replace, <a className="release" href={'#library/' + old.album}>#{old.album}</a>, was
                not deleted. Check both, then delete the old one there.
              </p>
            )}
          </div>
        )}
        {(job.status === 'needs_review' || job.retryable) && <SearchLinks job={job} />}
        {job.set_aside && <p>{aside(job)}</p>}
        {accepted && job.retryable && job.whole === false && (
          <p>
            {job.folders.length > 1
              ? 'Beets joined folders that may be different albums. Match again to review the first alone. Import the others from Beets.'
              : 'Other discs of this album are in separate folders. Match again to review them together.'}
          </p>
        )}
        {accepted && job.acceptable && job.as_is && (
          <div className="as-is">
            <AsIs job={job} accepted={accepted} />
          </div>
        )}
        {accepted && job.retryable && <Retry job={job} requested={accepted} />}
        {job.current && attention(job) && <Decide job={job} decided={decided} />}
      </section>
      {comparing && <Duplicates key={job.id} job={job} accepted={accepted} />}
      {job.candidates.length > 0 && (
        <section className="matches">
          <h3>
            Candidates <span className="total">{job.candidates.length}</span>
          </h3>
          {job.candidates.map((match, index) => (
            <Match job={job} match={match} accepted={accepted} key={index} />
          ))}
          {accepted && job.current && job.status === 'needs_review' && !importable && !job.set_aside && job.whole !== false && (
            <p className="note">
              {job.retryable && !job.acceptable && (job.whole === null || job.reason?.startsWith('source_'))
                ? 'Match again before choosing a release here.'
                : 'These releases cannot be imported from here. Use Beets directly.'}
            </p>
          )}
        </section>
      )}
      <details className="more" open={!job.candidates.length}>
        <summary>
          <FileMusic size={17} />
          Source details
          <ChevronRight size={16} />
        </summary>
        <div className="facts">
          {(job.folders.length ? job.folders : [job.source]).map((folder) => (
            <p key={folder}>
              <Files size={15} />
              {folder}
            </p>
          ))}
          <dl>
            <dt>Origin file</dt>
            <dd>{job.origin === null ? 'Unknown' : job.origin ? 'Present' : 'Missing'}</dd>
            <dt>Recommendation</dt>
            <dd>{job.recommendation || 'Unknown'}</dd>
            {job.decision && (
              <>
                <dt>Decision</dt>
                <dd>{job.decision}</dd>
              </>
            )}
            <dt>Last update</dt>
            <dd>{timestamp(job.updated)}</dd>
          </dl>
        </div>
      </details>
      <details className="more">
        <summary>
          <Clock3 size={17} />
          Import timeline
          <ChevronRight size={16} />
        </summary>
        <ol>
          {job.history.map((step, index) => (
            <li key={index}>
              <strong>{labels[step.status]}</strong>
              <small>{timestamp(step.at)}</small>
              {step.reason && <p>{reasons[step.reason] || step.reason.replaceAll('_', ' ')}</p>}
            </li>
          ))}
        </ol>
      </details>
    </>
  )
}
