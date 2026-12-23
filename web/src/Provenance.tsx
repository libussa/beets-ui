import { Files } from 'lucide-react'
import { fields } from './Compare'
import { type Job, timestamp } from './data'

const decisions: Record<string, string> = {
  automatic: 'Automatic',
  manual: 'Chosen by you',
  'as-is': 'Own tags kept, chosen by you',
}

/** Album tags of the files, and what the import made of them. */
function Changes({ job }: { job: Job }) {
  const { tags, stored } = job
  if (!tags) return <p>The original tags are unknown.</p>
  const rows = fields.filter(([key]) => tags[key] || stored?.[key])
  return (
    <>
      <table>
        <caption>Original tags</caption>
        <thead>
          <tr>
            <td />
            <th scope="col">Original tags</th>
            {stored && <th scope="col">After import</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map(([key, name]) => (
            <tr key={key} className={stored && stored[key] !== tags[key] ? 'differs' : undefined}>
              <th scope="row">{name}</th>
              <td>{tags[key] ?? '–'}</td>
              {stored && <td>{stored[key] ?? '–'}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      {job.status === 'imported' && !stored && <p>The tags after the import are unknown.</p>}
    </>
  )
}

function Titles({ job }: { job: Job }) {
  const chosen = job.status === 'imported' && job.release_id && job.candidates.find((c) => c.release_id === job.release_id)
  const changed = chosen ? chosen.mapping.filter((track) => track.title !== track.target) : []
  if (!changed.length) return null
  return (
    <>
      <p>Track titles that the chosen release changes: {changed.length}</p>
      <ul>
        {changed.map((track, i) => (
          <li key={i}>
            {track.title || 'Untitled'} → {track.target || 'Untitled'}
          </li>
        ))}
      </ul>
    </>
  )
}

/** Where an album came from. What was never recorded is shown as unknown. */
export function Provenance({ job }: { job: Job }) {
  const imported = job.status === 'imported'
  const facts = [
    ['Files written', timestamp(job.downloaded)],
    ['Attempt started', timestamp(job.started)],
    [imported ? 'Imported' : 'Last update', timestamp(job.updated)],
    (imported || job.decision) && ['Decision', (job.decision && (decisions[job.decision] || job.decision)) || 'Unknown'],
    ['Recommendation', job.recommendation || 'Unknown'],
    ['Origin file', job.origin === null ? 'Unknown' : job.origin ? 'Present' : 'Missing'],
    imported && !job.release_id && ['Release', job.decision === 'as-is' ? 'None' : 'Unknown'],
  ].filter((fact) => !!fact)
  return (
    <div className="facts provenance">
      {(job.folders.length ? job.folders : [job.source]).map((folder) => (
        <p className="folder" key={folder}>
          <Files size={15} />
          {folder}
        </p>
      ))}
      <dl>
        {facts.map(([name, value]) => [<dt key={name}>{name}</dt>, <dd key={name + 'value'}>{value}</dd>])}
      </dl>
      <Changes job={job} />
      <Titles job={job} />
    </div>
  )
}
